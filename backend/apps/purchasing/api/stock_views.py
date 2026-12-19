"""Requisitions, replenishment (suggestions minus what is already on order) and returns to supplier."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.inventory.services import replenishment
from apps.purchasing.models import GoodsReceipt, Requisition, SupplierReturn
from apps.purchasing.services import requisitions, supplier_returns


def _scope(request, company_id, branch_id):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first()
    if company is None or branch is None:
        raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
    return company, branch


class SuggestionsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("branch", OpenApiTypes.INT, required=True),
                               OpenApiParameter("days", OpenApiTypes.INT, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        try:
            company, branch = _scope(request, int(request.query_params["company"]), int(request.query_params["branch"]))
            days = int(request.query_params.get("days", 30))
        except (KeyError, ValueError):
            raise ValidationFailure("company and branch are required numbers.", code="bad_parameter") from None
        return Response({"results": replenishment.suggest(actor=request.user, branch=branch, days=days, incoming=requisitions.on_order(branch))})


class RequisitionLineIn(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)


class RequisitionIn(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    from_suggestions = serializers.BooleanField(required=False, default=False)
    days = serializers.IntegerField(required=False, default=30, min_value=1, max_value=365)
    lines = RequisitionLineIn(many=True, required=False)


class CancelIn(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


def _req(r: Requisition) -> dict:
    return {"id": r.pk, "reference": r.reference, "status": r.status, "source": r.source, "note": r.note, "branch": r.branch_id,
            "lines": [{"variant": x.variant_id, "quantity": f"{x.quantity:f}"} for x in r.lines.unscoped().order_by("variant_id")]}


class RequisitionsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        rows = Requisition.objects.for_user(request.user).filter(company_id=request.query_params.get("company") or 0).order_by("-id")[:100]
        return Response({"results": [_req(r) for r in rows]})

    @extend_schema(request=RequisitionIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        body = RequisitionIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        if d["from_suggestions"]:
            r = requisitions.from_suggestions(actor=request.user, company=company, branch=branch, client_key=d["client_key"], days=d["days"])
        else:
            r = requisitions.create(actor=request.user, company=company, branch=branch, client_key=d["client_key"], note=d["note"],
                                    lines=[(x["variant"], x["quantity"]) for x in d.get("lines", [])])
        return Response(_req(r), status=status.HTTP_201_CREATED)


class RequisitionCancelView(APIView):
    @extend_schema(request=CancelIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        body = CancelIn(data=request.data)
        body.is_valid(raise_exception=True)
        r = Requisition.objects.for_user(request.user).filter(pk=pk).first()
        if r is None:
            raise ValidationFailure("Unknown requisition.", code="not_found")
        return Response(_req(requisitions.cancel(actor=request.user, requisition=r, reason=body.validated_data["reason"])))


class SupplierReturnLineIn(serializers.Serializer):
    line_no = serializers.IntegerField(min_value=1)
    quantity = serializers.CharField(max_length=24)


class SupplierReturnIn(serializers.Serializer):
    company = serializers.IntegerField()
    receipt = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    reason = serializers.CharField(max_length=500)
    from_location = serializers.IntegerField(required=False, allow_null=True, default=None)
    release_hold_ref = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    second_person = serializers.IntegerField(required=False, allow_null=True, default=None)
    lines = SupplierReturnLineIn(many=True)


def _ret(r: SupplierReturn) -> dict:
    return {"id": r.pk, "reference": r.reference, "receipt": r.receipt_id, "supplier": r.supplier_id, "credit_status": r.credit_status, "total_value": f"{r.total_value:f}",
            "reason": r.reason, "lines": [{"receipt_line": x.receipt_line.line_no, "quantity": f"{x.quantity:f}", "cost": f"{x.cost_amount:f}"} for x in r.lines.unscoped().select_related("receipt_line")]}


class SupplierReturnsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        rows = SupplierReturn.objects.for_user(request.user).filter(company_id=request.query_params.get("company") or 0).order_by("-id")[:100]
        return Response({"results": [_ret(r) for r in rows]})

    @extend_schema(request=SupplierReturnIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        body = SupplierReturnIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = Company.objects.for_user(request.user).filter(pk=d["company"]).first()
        receipt = GoodsReceipt.objects.for_user(request.user).filter(pk=d["receipt"], company_id=d["company"]).first()
        if company is None or receipt is None:
            raise ValidationFailure("Unknown receipt.", code="not_found")
        loc = None
        if d["from_location"]:
            loc = StockLocation.objects.for_user(request.user).filter(pk=d["from_location"], company_id=company.pk).first()
            if loc is None:
                raise ValidationFailure("Unknown location.", code="not_found")
        second = None
        if d["second_person"]:
            from django.contrib.auth import get_user_model
            second = get_user_model().objects.filter(pk=d["second_person"], is_active=True).first()
        r = supplier_returns.return_to_supplier(actor=request.user, company=company, receipt=receipt, client_key=d["client_key"], reason=d["reason"], from_location=loc,
                                                lines=[supplier_returns.ReturnLineIn(x["line_no"], x["quantity"]) for x in d["lines"]],
                                                release_hold_ref=d["release_hold_ref"] or None, second_person=second)
        return Response(_ret(r), status=status.HTTP_201_CREATED)
