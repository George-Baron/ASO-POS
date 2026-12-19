from __future__ import annotations

from dataclasses import asdict
from datetime import date

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.permissions import ActionPermission, MfaEnrolmentComplete
from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import rbac
from apps.inventory.pricing import selectors as sel
from apps.inventory.pricing import services as svc
from apps.inventory.pricing.models import PriceHistory, PriceLevel, PriceList, PriceListItem

from . import serializers as s


def _company(request, company_id) -> Company:
    c = Company.objects.for_user(request.user).filter(pk=company_id).first()
    if c is None:
        raise ValidationFailure("Unknown company.", code="company_required")
    return c


class PriceLevelViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, ScopedViewSet):
    model, serializer_class = PriceLevel, s.PriceLevelSerializer
    http_method_names = ["get", "post", "head", "options"]
    company_level_permissions = True
    permission_map = {"list": "inventory.pricing.view", "retrieve": "inventory.pricing.view",
                      "create": "inventory.pricing.manage", "standard": "inventory.pricing.manage",
                      "set_active": "inventory.pricing.manage"}

    def perform_create(self, serializer):
        d = serializer.validated_data
        serializer.instance = svc.create_level(actor=self.request.user, company=d["company"], code=d["code"], name=d["name"],
                                               sort_order=d.get("sort_order", 0))

    @extend_schema(request=None, responses={201: s.PriceLevelSerializer(many=True)})
    @action(detail=False, methods=["post"], url_path="standard")
    def standard(self, request):
        company = _company(request, request.query_params.get("company"))
        made = svc.create_standard_levels(actor=request.user, company=company)
        return Response(s.PriceLevelSerializer(made, many=True).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: s.PriceLevelSerializer})
    @action(detail=True, methods=["post"], url_path="set-active")
    def set_active(self, request, pk=None):
        active = str(request.query_params.get("active", "true")).lower() != "false"
        return Response(s.PriceLevelSerializer(svc.set_level_active(actor=request.user, level=self.get_object(), active=active)).data)


class PriceListViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = PriceList, s.PriceListSerializer
    http_method_names = ["get", "post", "put", "head", "options"]
    permission_map = {"list": "inventory.pricing.view", "retrieve": "inventory.pricing.view", "below_cost": "inventory.pricing.view",
                      "create": "inventory.pricing.manage", "items": "inventory.pricing.manage",
                      "submit": "inventory.pricing.manage", "cancel": "inventory.pricing.manage",
                      "revise": "inventory.pricing.manage", "publish": "inventory.pricing.publish",
                      "withdraw": "inventory.pricing.publish"}

    def get_queryset(self):
        u = self.request.user
        items = PriceListItem.objects.for_user(u).select_related("variant").order_by("variant_id", "min_quantity")
        qs = PriceList.objects.for_user(u).select_related("level").prefetch_related(Prefetch("items", queryset=items))
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs.order_by("-created_at", "-pk")

    def _out(self, pl, code=status.HTTP_200_OK):
        return Response(s.PriceListSerializer(self.get_queryset().get(pk=pl.pk)).data, status=code)

    @staticmethod
    def _items(rows):
        return [svc.ItemIn(r["variant"], r["method"], r["value"], r["min_quantity"], r.get("packaging_id")) for r in rows]

    @extend_schema(request=s.PriceListCreateSerializer, responses={201: s.PriceListSerializer})
    def create(self, request, *args, **kwargs):
        body = s.PriceListCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = _company(request, d["company"])
        level = PriceLevel.objects.for_user(request.user).filter(pk=d["level"], company=company).first()
        branch = Branch.objects.for_user(request.user).filter(pk=d["branch"], company=company).first() if d["branch"] else None
        if level is None or (d["branch"] and branch is None):
            raise ValidationFailure("Unknown price level or branch.", code="unknown_scope")
        pl = svc.create_price_list(actor=request.user, company=company, name=d["name"], level=level, start_date=d["start_date"],
                                   end_date=d["end_date"], branch=branch, priority=d["priority"],
                                   default_method=d["default_method"], default_value=d["default_value"], items=self._items(d["items"]))
        return self._out(pl, status.HTTP_201_CREATED)

    @extend_schema(request=s.ItemsReplaceSerializer, responses={200: s.PriceListSerializer})
    @action(detail=True, methods=["put"])
    def items(self, request, pk=None):
        body = s.ItemsReplaceSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        pl = self.get_object()
        svc.replace_items(actor=request.user, price_list=pl, items=self._items(body.validated_data["items"]))
        return self._out(pl)

    @extend_schema(request=None, responses={200: s.PriceListSerializer})
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        pl = self.get_object()
        svc.submit_price_list(actor=request.user, price_list=pl)
        return self._out(pl)

    @extend_schema(request=None, responses={200: s.PriceListSerializer})
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        pl = self.get_object()
        svc.publish_price_list(actor=request.user, price_list=pl)
        return self._out(pl)

    @extend_schema(request=None, responses={201: s.PriceListSerializer})
    @action(detail=True, methods=["post"])
    def revise(self, request, pk=None):
        return self._out(svc.revise_price_list(actor=request.user, price_list=self.get_object()), status.HTTP_201_CREATED)

    @extend_schema(request=s.PricingReasonSerializer, responses={200: s.PriceListSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = s.PricingReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        pl = self.get_object()
        svc.cancel_price_list(actor=request.user, price_list=pl, reason=body.validated_data["reason"])
        return self._out(pl)

    @extend_schema(request=s.PricingReasonSerializer, responses={200: s.PriceListSerializer})
    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        body = s.PricingReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        pl = self.get_object()
        svc.deactivate_price_list(actor=request.user, price_list=pl, reason=body.validated_data["reason"])
        return self._out(pl)

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["get"], url_path="below-cost")
    def below_cost(self, request, pk=None):
        return Response({"items": sel.below_cost_items(self.get_object())})


class PriceHistoryViewSet(mixins.ListModelMixin, ScopedViewSet):
    model, serializer_class = PriceHistory, s.HistorySerializer
    http_method_names = ["get", "head", "options"]
    company_level_permissions = True
    permission_map = {"list": "inventory.pricing.view"}

    def get_queryset(self):
        qs = PriceHistory.objects.for_user(self.request.user).select_related("variant", "price_list").order_by("-id")
        if v := self.request.query_params.get("variant"):
            qs = qs.filter(variant_id=v) if v.isdigit() else qs.none()
        return qs


class _PricingAPIView(APIView):
    permission_classes = [ActionPermission]
    permission_map: dict = {}

    def get_permissions(self):
        return [IsAuthenticated(), MfaEnrolmentComplete(), ActionPermission()]


class ResolveView(_PricingAPIView):
    action = "get"
    permission_map = {"get": "inventory.pricing.view"}

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True),
                               OpenApiParameter("variant", OpenApiTypes.INT, required=True),
                               OpenApiParameter("branch", OpenApiTypes.INT), OpenApiParameter("quantity", OpenApiTypes.STR),
                               OpenApiParameter("level", OpenApiTypes.STR), OpenApiParameter("date", OpenApiTypes.DATE),
                               OpenApiParameter("packaging", OpenApiTypes.INT)],
                   responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        p = request.query_params
        try:
            company_id, variant_id = int(p["company"]), int(p["variant"])
            branch_id = int(p["branch"]) if p.get("branch") else None
            on_date = date.fromisoformat(p["date"]) if p.get("date") else None
            packaging_id = int(p["packaging"]) if p.get("packaging") else None
        except (KeyError, ValueError):
            raise ValidationFailure("company and variant are required; branch must be a number and date YYYY-MM-DD.",
                                    code="bad_request") from None
        rbac.require_perm(request.user, "inventory.pricing.view", company_id, branch_id)
        r = sel.resolve_price(company_id, variant_id, branch_id=branch_id, quantity=p.get("quantity", "1"),
                              level_code=p.get("level") or None, on_date=on_date, packaging_id=packaging_id)
        return Response({k: (str(v) if not isinstance(v, (list, int, bool, str, type(None))) else v) for k, v in asdict(r).items()})


class SettingsView(_PricingAPIView):
    permission_map = {"get": "inventory.pricing.view", "put": "inventory.pricing.manage"}

    @property
    def action(self):
        return self.request.method.lower()

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        company = _company(request, request.query_params.get("company"))
        rbac.require_company_perm(request.user, "inventory.pricing.view", company.pk)
        method, step = sel.get_settings(company.pk)
        return Response({"company": company.pk, "costing_method": method, "rounding_step": str(step),
                         "enabled_costing_methods": sorted(svc.ENABLED_COSTING_METHODS)})

    @extend_schema(request=s.SettingsSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.SettingsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = _company(request, d["company"])
        row = svc.set_settings(actor=request.user, company=company, costing_method=d.get("costing_method"),
                               rounding_step=d.get("rounding_step"))
        return Response({"company": company.pk, "costing_method": row.costing_method, "rounding_step": str(row.rounding_step)})
