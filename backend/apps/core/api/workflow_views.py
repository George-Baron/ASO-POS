"""Approvals centre, delegation, document history and reopen requests."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import ValidationFailure
from apps.core.models import ApprovalDelegation, Company, User
from apps.core.selectors.workflow import history_for
from apps.core.services import approvals, rbac
from apps.core.services import workflow as wfs


def _company(request, raw):
    try:
        cid = int(raw)
    except (TypeError, ValueError):
        raise ValidationFailure("company is required.", code="bad_parameter") from None
    c = Company.objects.for_user(request.user).filter(pk=cid).first()
    if c is None:
        raise ValidationFailure("Unknown company.", code="unknown_scope")
    return c


class CentreView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("view", OpenApiTypes.STR)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company"))
        return Response({"results": approvals.centre(actor=request.user, company_id=c.pk, view=request.query_params.get("view", "pending"))})


class ApprovalDelegateIn(serializers.Serializer):
    company = serializers.IntegerField()
    delegate = serializers.IntegerField()
    ends_at = serializers.DateTimeField()
    reason = serializers.CharField(max_length=300)


def _row(d: ApprovalDelegation) -> dict:
    return {"id": d.pk, "delegator": d.delegator.email, "delegate": d.delegate.email, "starts_at": d.starts_at, "ends_at": d.ends_at, "reason": d.reason,
            "revoked": d.revoked_at is not None, "active": d.revoked_at is None and d.starts_at <= timezone.now() < d.ends_at}


class DelegationsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company"))
        rbac.require_perm(request.user, "core.approval.view", c.pk)
        qs = ApprovalDelegation.objects.for_user(request.user).filter(company=c).select_related("delegator", "delegate")[:100]
        return Response({"results": [_row(d) for d in qs]})

    @extend_schema(request=ApprovalDelegateIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        d = ApprovalDelegateIn(data=request.data)
        d.is_valid(raise_exception=True)
        v = d.validated_data
        c = _company(request, v["company"])
        to = User.objects.filter(pk=v["delegate"]).first()
        if to is None:
            raise ValidationFailure("Unknown person.", code="unknown_user")
        row = approvals.delegate(actor=request.user, company=c, delegate_to=to, ends_at=v["ends_at"], reason=v["reason"])
        return Response(_row(row), status=status.HTTP_201_CREATED)


class DelegationRevokeView(APIView):
    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        d = ApprovalDelegation.objects.for_user(request.user).select_related("delegator", "delegate").filter(pk=pk).first()
        if d is None:
            raise ValidationFailure("Unknown delegation.", code="unknown_delegation")
        return Response(_row(approvals.revoke_delegation(actor=request.user, delegation=d)))


class HistoryView(APIView):
    @extend_schema(parameters=[OpenApiParameter("doc_type", OpenApiTypes.STR, required=True), OpenApiParameter("doc_id", OpenApiTypes.STR, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        t, i = request.query_params.get("doc_type"), request.query_params.get("doc_id")
        if not t or not i:
            raise ValidationFailure("doc_type and doc_id are required.", code="bad_parameter")
        rows = history_for(request.user, t, i).select_related("actor")
        return Response({"results": [{"id": h.pk, "from": h.from_status, "to": h.to_status, "by": h.actor.email if h.actor else None, "reason": h.reason,
                                      "at": h.occurred_at, "approval_request": h.approval_request_id} for h in rows]})


class WorkflowReopenIn(serializers.Serializer):
    doc_type = serializers.CharField(max_length=40)
    doc_id = serializers.CharField(max_length=64)
    reason = serializers.CharField(max_length=500)
    amount = serializers.DecimalField(max_digits=20, decimal_places=4, min_value=0, default=Decimal("0"))


class ReopenView(APIView):
    @extend_schema(request=WorkflowReopenIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        d = WorkflowReopenIn(data=request.data)
        d.is_valid(raise_exception=True)
        v = d.validated_data
        dt = wfs._registry.get(v["doc_type"])
        if dt is None:
            raise ValidationFailure("Unknown document type.", code="unregistered_type")
        doc = dt.model.objects.for_user(request.user).filter(pk=v["doc_id"]).first()
        if doc is None:
            raise ValidationFailure("Unknown document.", code="unknown_document")
        req = wfs.request_reopen(doc, actor=request.user, amount=v["amount"], reason=v["reason"])
        return Response({"approval": req.reference, "id": req.pk}, status=status.HTTP_201_CREATED)
