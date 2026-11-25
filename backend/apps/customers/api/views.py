from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.models.scoping import compute_scope
from apps.core.services import rbac
from apps.customers.models import Customer, LoyaltyEntry
from apps.customers.selectors import customers as sel
from apps.customers.services import customers as svc
from apps.customers.services import loyalty, loyalty_rule

from . import serializers as s


def _company_id(request) -> int:
    raw = request.query_params.get("company")
    if raw and raw.isdigit():
        return int(raw)
    visible = compute_scope(request.user).visible_companies
    if not raw and len(visible) == 1:
        return next(iter(visible))
    raise ValidationFailure("company is required.", code="company_required")


class CustomerViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin,
                      ScopedViewSet):
    model, serializer_class = Customer, s.CustomerSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    company_level_permissions = True
    permission_map = {"list": "customers.customer.view", "retrieve": "customers.customer.view",
                      "create": "customers.customer.create", "partial_update": "customers.customer.update",
                      "check_phone": "customers.customer.view", "loyalty": "customers.customer.view",
                      "loyalty_adjust": "customers.loyalty.post"}

    def get_queryset(self):
        qs = Customer.objects.for_user(self.request.user).select_related("loyalty_account").order_by("name", "pk")
        if self.action == "list":
            return sel.list_customers(self.request.user, _company_id(self.request), q=self.request.query_params.get("q", ""))
        return qs

    def perform_create(self, serializer):
        d = serializer.validated_data
        serializer.instance = svc.create_customer(actor=self.request.user, company=d["company"], name=d["name"],
                                                  phone=d.get("phone", ""), email=d.get("email", ""))

    def perform_update(self, serializer):
        d = dict(serializer.validated_data)
        d.pop("company", None)
        serializer.instance = svc.update_customer(actor=self.request.user, customer=serializer.instance, **d)

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT), OpenApiParameter("phone", OpenApiTypes.STR, required=True)],
                   responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["get"], url_path="check-phone")
    def check_phone(self, request):
        c = sel.find_by_phone(request.user, _company_id(request), request.query_params.get("phone", ""))
        return Response({"customer": s.CustomerSerializer(c).data if c else None})

    @extend_schema(responses={200: s.LoyaltyEntrySerializer(many=True)})
    @action(detail=True, methods=["get"])
    def loyalty(self, request, pk=None):
        c = self.get_object()
        qs = LoyaltyEntry.objects.for_user(request.user).filter(account__customer=c).order_by("-id")
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(s.LoyaltyEntrySerializer(page, many=True).data)

    @extend_schema(request=s.AdjustSerializer, responses={201: s.LoyaltyEntrySerializer, 200: s.LoyaltyEntrySerializer})
    @action(detail=True, methods=["post"], url_path="loyalty-adjust")
    def loyalty_adjust(self, request, pk=None):
        body = s.AdjustSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        entry, created = loyalty.post_points(actor=request.user, customer=self.get_object(), points=d["points"], kind="adjust",
                                             source_type="manual", source_id=d["key"], memo=d["memo"])
        return Response(s.LoyaltyEntrySerializer(entry).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class LoyaltyRuleView(APIView):
    """How many points a sale earns. Off until a company sets it; the numbers are its own."""

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: s.LoyaltyRuleSerializer})
    def get(self, request):
        cid = _company_id(request)
        rbac.require_company_perm(request.user, "customers.customer.view", cid)
        return Response({"company": cid, **loyalty_rule.rule(cid)})

    @extend_schema(request=s.LoyaltyRuleSerializer, responses={200: s.LoyaltyRuleSerializer})
    def put(self, request):
        body = s.LoyaltyRuleSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = Company.objects.for_user(request.user).filter(pk=d["company"]).first()
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        out = loyalty_rule.set_rule(actor=request.user, company=company, earn_points=d["earn_points"], per_amount=d["per_amount"])
        return Response({"company": company.pk, **out})
