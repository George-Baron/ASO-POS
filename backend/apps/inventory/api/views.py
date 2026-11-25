from __future__ import annotations

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.permissions import ActionPermission, MfaEnrolmentComplete
from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import rbac
from apps.inventory.models import StockAdjustment, StockAdjustmentLine, StockMove, StockMoveLine, StockQuant
from apps.inventory.services import adjustments as adj_svc
from apps.inventory.services import ledger

from . import serializers as s

VIEW = "inventory.stock.view"


class ReadOnlyStockViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    http_method_names = ["get", "head", "options"]
    permission_map = {"list": VIEW, "retrieve": VIEW}


class StockOnHandViewSet(ReadOnlyStockViewSet):
    model, serializer_class = StockQuant, s.StockQuantSerializer

    def get_queryset(self):
        qs = super().get_queryset().select_related("variant__product", "location", "batch")
        p = self.request.query_params
        for param, field in (("branch", "branch_id"), ("location", "location_id"), ("variant", "variant_id")):
            if param in p:
                qs = qs.filter(**{field: p[param]})
        if p.get("include_zero") != "true":
            qs = qs.exclude(quantity=0)
        return qs.order_by("branch_id", "location_id", "variant_id", "batch_id")


class StockMoveViewSet(ReadOnlyStockViewSet):
    model, serializer_class = StockMove, s.StockMoveSerializer

    def get_queryset(self):
        from django.db.models import Prefetch

        qs = super().get_queryset().prefetch_related(
            Prefetch("lines", queryset=StockMoveLine.objects.unscoped().select_related("variant")))
        p = self.request.query_params
        for param, field in (("branch", "branch_id"), ("source_type", "source_type"), ("source_id", "source_id")):
            if param in p:
                qs = qs.filter(**{field: p[param]})
        if "variant" in p:
            qs = qs.filter(lines__variant_id=p["variant"]).distinct()
        return qs.order_by("-id")


class ValuationView(APIView):
    """Stock value at cost for one branch (optionally one variant), from the FIFO layers."""

    action = "get"
    permission_map = {"get": VIEW}

    def get_permissions(self):
        return [IsAuthenticated(), MfaEnrolmentComplete(), ActionPermission()]

    @extend_schema(parameters=[OpenApiParameter("branch", OpenApiTypes.INT, required=True),
                               OpenApiParameter("variant", OpenApiTypes.INT)], responses={200: s.ValuationSerializer})
    def get(self, request):
        try:
            branch_id = int(request.query_params.get("branch", ""))
        except ValueError:
            raise ValidationFailure("branch is required.", code="branch_required") from None
        branch = Branch.objects.for_user(request.user).filter(pk=branch_id).first()
        if branch is None:
            raise NotFound("Unknown branch.")
        rbac.require_perm(request.user, VIEW, branch.company_id, branch.pk)
        variant = request.query_params.get("variant")
        value = ledger.stock_value(branch.pk, int(variant) if variant else None)
        return Response(s.ValuationSerializer({"branch": branch.pk, "variant": int(variant) if variant else None,
                                               "value": value}).data)


class AdjustmentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Create a draft, submit it for approval, post it once approved, or cancel it. Approving or rejecting happens in
    the core approvals API; no status can be set here."""

    model, serializer_class = StockAdjustment, s.AdjustmentSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "inventory.adjustment.view", "retrieve": "inventory.adjustment.view",
                      "create": "inventory.adjustment.create", "submit": "inventory.adjustment.create",
                      "cancel": "inventory.adjustment.create", "post": "inventory.adjustment.post"}

    def get_queryset(self):
        u = self.request.user
        lines = StockAdjustmentLine.objects.for_user(u).select_related("variant", "location").order_by("line_no")
        qs = StockAdjustment.objects.for_user(u).prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, adjustment, code=status.HTTP_200_OK):
        return Response(s.AdjustmentSerializer(self.get_queryset().get(pk=adjustment.pk)).data, status=code)

    @extend_schema(request=s.AdjustmentCreateSerializer, responses={201: s.AdjustmentSerializer})
    def create(self, request, *args, **kwargs):
        body = s.AdjustmentCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = Company.objects.for_user(request.user).filter(pk=d["company"]).first()
        branch = Branch.objects.for_user(request.user).filter(pk=d["branch"], company_id=d["company"]).first()
        if company is None or branch is None:
            raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
        a = adj_svc.create_adjustment(
            actor=request.user, company=company, branch=branch, reason_code=d["reason_code"], memo=d["memo"],
            lines=[adj_svc.AdjLineIn(x["variant"], x["location"], x["quantity_delta"], x["unit_cost"], x["batch"])
                   for x in d["lines"]])
        return self._out(a, status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: s.AdjustmentSerializer})
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        a = self.get_object()
        adj_svc.submit_adjustment(actor=request.user, adjustment=a)
        return self._out(a)

    @extend_schema(request=s.AdjustmentPostSerializer, responses={200: s.AdjustmentSerializer})
    @action(detail=True, methods=["post"], url_path="post")
    def post(self, request, pk=None):
        body = s.AdjustmentPostSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        a = self.get_object()
        adj_svc.post_adjustment(actor=request.user, adjustment=a, entry_date=body.validated_data.get("entry_date"))
        return self._out(a)

    @extend_schema(request=s.AdjustmentCancelSerializer, responses={200: s.AdjustmentSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = s.AdjustmentCancelSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        a = self.get_object()
        adj_svc.cancel_adjustment(actor=request.user, adjustment=a, reason=body.validated_data["reason"])
        return self._out(a)


class InventoryAccountsView(APIView):
    """Which ledger accounts stock adjustments post to. Adjustments cannot be posted until both are set."""

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        cid = request.query_params.get("company", "")
        company = Company.objects.for_user(request.user).filter(pk=cid).first() if cid.isdigit() else None
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        rbac.require_perm(request.user, adj_svc.SETUP, company.pk)
        return Response(adj_svc.inventory_accounts_view(company_id=company.pk))

    @extend_schema(request=s.InventoryAccountsSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.InventoryAccountsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = Company.objects.for_user(request.user).filter(pk=d["company"]).first()
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        adj_svc.set_inventory_accounts_by_id(actor=request.user, company=company, inventory_id=d["inventory"], adjustment_id=d["adjustment"])
        return Response(adj_svc.inventory_accounts_view(company_id=company.pk))
