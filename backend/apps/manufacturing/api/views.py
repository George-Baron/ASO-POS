"""Manufacturing API: recipes, production orders and the accounts they post to."""

from __future__ import annotations

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.models import Account
from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import rbac
from apps.manufacturing.models import (
    Bom,
    BomComponent,
    ManufacturingAccounts,
    ProductionIssue,
    ProductionOrder,
    ProductionOrderComponent,
    ProductionReceipt,
    QualityCheck,
)
from apps.manufacturing.services import boms as bom_svc
from apps.manufacturing.services import production as svc
from apps.manufacturing.services import setup as setup_svc

from . import serializers as s


def _scope(request, company_id, branch_id=None):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first() if branch_id is not None else None
    if company is None or (branch_id is not None and branch is None):
        raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
    return company, branch


class AccountsView(APIView):
    throttle_scope = "sensitive"

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        company_id = int(request.query_params.get("company", 0) or 0)
        rbac.require_company_perm(request.user, "manufacturing.setup.manage", company_id)
        row = ManufacturingAccounts.objects.unscoped().filter(company_id=company_id).first()
        return Response({"company": company_id, "inventory": row.inventory_id if row else None, "wip": row.wip_id if row else None,
                         "conversion": row.conversion_id if row else None})

    @extend_schema(request=s.MfgAccountsSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.MfgAccountsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        acct = {k: Account.objects.unscoped().filter(pk=d[k], company=company).first() for k in ("inventory", "wip", "conversion")}
        row = setup_svc.set_accounts(actor=request.user, company=company, **acct)
        return Response({"company": company.pk, "inventory": row.inventory_id, "wip": row.wip_id, "conversion": row.conversion_id})


class BomViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = Bom, s.BomSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {"list": "manufacturing.bom.view", "retrieve": "manufacturing.bom.view", "create": "manufacturing.bom.manage", "partial_update": "manufacturing.bom.manage"}
    company_level_permissions = True

    def get_queryset(self):
        comps = BomComponent.objects.for_user(self.request.user).select_related("variant")
        qs = Bom.objects.for_user(self.request.user).select_related("output_variant").prefetch_related(Prefetch("components", queryset=comps)).order_by("code")
        if self.request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return qs

    @staticmethod
    def _comps(rows):
        return [bom_svc.ComponentIn(r["variant"], r["quantity"], r.get("scrap_percent", "0")) for r in rows]

    @extend_schema(request=s.BomCreateSerializer, responses={201: s.BomSerializer})
    def create(self, request, *args, **kwargs):
        body = s.BomCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        bom = bom_svc.create_bom(actor=request.user, company=company, code=d["code"], name=d["name"], output_variant_id=d["output_variant"],
                                 output_quantity=d["output_quantity"], components=self._comps(d["components"]), requires_quality_check=d["requires_quality_check"])
        return Response(s.BomSerializer(self.get_queryset().get(pk=bom.pk)).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=s.BomUpdateSerializer, responses={200: s.BomSerializer})
    def partial_update(self, request, *args, **kwargs):
        body = s.BomUpdateSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        d = dict(body.validated_data)
        bom = self.get_object()
        if "components" in d:
            d["components"] = self._comps(d["components"])
        bom_svc.update_bom(actor=request.user, bom=bom, **d)
        return Response(s.BomSerializer(self.get_queryset().get(pk=bom.pk)).data)


class ProductionOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = ProductionOrder, s.ProductionOrderSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "manufacturing.order.view", "retrieve": "manufacturing.order.view", "create": "manufacturing.order.manage",
                      "release": "manufacturing.order.manage", "cancel": "manufacturing.order.manage", "issue": "manufacturing.order.issue",
                      "reverse_issue": "manufacturing.order.issue", "check": "manufacturing.order.complete", "complete": "manufacturing.order.complete",
                      "reverse_completion": "manufacturing.order.complete"}

    def get_queryset(self):
        u = self.request.user
        comps = ProductionOrderComponent.objects.for_user(u).select_related("variant")
        issues = ProductionIssue.objects.for_user(u).select_related("reversal").order_by("pk")
        checks = QualityCheck.objects.for_user(u).order_by("pk")
        receipts = ProductionReceipt.objects.for_user(u).select_related("reversal")
        qs = (ProductionOrder.objects.for_user(u).select_related("bom", "output_variant")
              .prefetch_related(Prefetch("components", queryset=comps), Prefetch("issues", queryset=issues), Prefetch("checks", queryset=checks),
                                Prefetch("receipts", queryset=receipts)).order_by("-created_at", "-pk"))
        p = self.request.query_params
        if st := p.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, o, code=status.HTTP_200_OK):
        return Response(s.ProductionOrderSerializer(self.get_queryset().get(pk=o.pk)).data, status=code)

    @extend_schema(request=s.ProductionOrderCreateSerializer, responses={201: s.ProductionOrderSerializer, 200: s.ProductionOrderSerializer})
    def create(self, request, *args, **kwargs):
        body = s.ProductionOrderCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        bom = Bom.objects.for_user(request.user).filter(pk=d["bom"], company_id=company.pk).first()
        src = StockLocation.objects.for_user(request.user).filter(pk=d["source_location"], company_id=company.pk).first()
        out = StockLocation.objects.for_user(request.user).filter(pk=d["output_location"], company_id=company.pk).first()
        if bom is None or src is None or out is None:
            raise ValidationFailure("Unknown recipe or location.", code="unknown_reference")
        order, created = svc.create_order(actor=request.user, company=company, branch=branch, bom=bom, planned_quantity=d["planned_quantity"], source_location=src,
                                          output_location=out, client_key=d["client_key"], memo=d["memo"])
        return self._out(order, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=None, responses={200: s.ProductionOrderSerializer})
    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        o = self.get_object()
        svc.release_order(actor=request.user, order=o)
        return self._out(o)

    @extend_schema(request=s.MfgReasonSerializer, responses={200: s.ProductionOrderSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = s.MfgReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        o = self.get_object()
        svc.cancel_order(actor=request.user, order=o, reason=body.validated_data["reason"])
        return self._out(o)

    @extend_schema(request=s.IssueCreateSerializer, responses={200: s.ProductionOrderSerializer, 201: s.ProductionOrderSerializer})
    @action(detail=True, methods=["post"])
    def issue(self, request, pk=None):
        body = s.IssueCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        o = self.get_object()
        _, created = svc.issue_materials(actor=request.user, order=o, client_key=d["client_key"], lines=[svc.IssueIn(x["variant"], x["quantity"]) for x in d["lines"]])
        return self._out(o, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=s.IssueReverseSerializer, responses={200: s.ProductionOrderSerializer})
    @action(detail=True, methods=["post"], url_path="reverse-issue")
    def reverse_issue(self, request, pk=None):
        body = s.IssueReverseSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        o = self.get_object()
        issue = ProductionIssue.objects.for_user(request.user).filter(pk=body.validated_data["issue"], order=o).first()
        if issue is None:
            raise ValidationFailure("Unknown issue.", code="unknown_issue")
        svc.reverse_issue(actor=request.user, issue=issue, reason=body.validated_data["reason"])
        return self._out(o)

    @extend_schema(request=s.CheckCreateSerializer, responses={201: s.ProductionOrderSerializer})
    @action(detail=True, methods=["post"])
    def check(self, request, pk=None):
        body = s.CheckCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        o = self.get_object()
        svc.record_quality_check(actor=request.user, order=o, checked_quantity=d["checked_quantity"], rejected_quantity=d["rejected_quantity"], passed=d["passed"], notes=d["notes"])
        return self._out(o, status.HTTP_201_CREATED)

    @extend_schema(request=s.CompleteSerializer, responses={200: s.ProductionOrderSerializer})
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        body = s.CompleteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        o = self.get_object()
        svc.complete_order(actor=request.user, order=o, good_quantity=d["good_quantity"], rejected_quantity=d["rejected_quantity"], conversion_cost=d["conversion_cost"])
        return self._out(o)

    @extend_schema(request=s.MfgReasonSerializer, responses={200: s.ProductionOrderSerializer})
    @action(detail=True, methods=["post"], url_path="reverse-completion")
    def reverse_completion(self, request, pk=None):
        body = s.MfgReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        o = self.get_object()
        svc.reverse_completion(actor=request.user, order=o, reason=body.validated_data["reason"])
        return self._out(o)
