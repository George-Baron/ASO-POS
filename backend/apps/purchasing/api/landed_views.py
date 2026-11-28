"""Landed cost on goods receipts."""

from __future__ import annotations

from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounting.models import Account
from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.purchasing.models import GoodsReceipt, LandedCost, LandedCostLine
from apps.purchasing.services import landed as svc

from .views import _scope


class LandedLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="receipt_line.variant.sku", read_only=True)

    class Meta:
        model = LandedCostLine
        fields = ["receipt_line", "sku", "allocated"]
        read_only_fields = fields


class LandedCostSerializer(serializers.ModelSerializer):
    lines = LandedLineSerializer(many=True, read_only=True)
    receipt_reference = serializers.CharField(source="receipt.reference", read_only=True)
    reversed = serializers.SerializerMethodField()
    reversal_reason = serializers.SerializerMethodField()

    class Meta:
        model = LandedCost
        fields = ["id", "company", "branch", "reference", "receipt", "receipt_reference", "charge_type", "description", "method", "amount", "credit_account",
                  "expense_account", "inventory_value", "expensed_value", "entry_date", "created_at", "reversed", "reversal_reason", "lines"]
        read_only_fields = fields

    def get_reversed(self, obj) -> bool:
        return hasattr(obj, "reversal")

    def get_reversal_reason(self, obj) -> str:
        return obj.reversal.reason if hasattr(obj, "reversal") else ""


class LandedCostCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    receipt = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    charge_type = serializers.CharField(max_length=12)
    description = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    method = serializers.CharField(max_length=10)
    amount = serializers.CharField(max_length=24)
    credit_account = serializers.IntegerField()
    expense_account = serializers.IntegerField(required=False, allow_null=True, default=None)
    entry_date = serializers.DateField(required=False, allow_null=True, default=None)


class LandedReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class LandedCostViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = LandedCost, LandedCostSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "purchasing.landed.view", "retrieve": "purchasing.landed.view", "create": "purchasing.landed.create", "reverse": "purchasing.landed.reverse"}

    def get_queryset(self):
        u = self.request.user
        lines = LandedCostLine.objects.for_user(u).select_related("receipt_line__variant").order_by("receipt_line_id")
        qs = LandedCost.objects.for_user(u).select_related("receipt", "reversal").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")
        if r := self.request.query_params.get("receipt"):
            qs = qs.filter(receipt_id=r)
        return qs

    def _out(self, lc, code=status.HTTP_200_OK):
        return Response(LandedCostSerializer(self.get_queryset().get(pk=lc.pk)).data, status=code)

    @extend_schema(request=LandedCostCreateSerializer, responses={201: LandedCostSerializer, 200: LandedCostSerializer})
    def create(self, request, *args, **kwargs):
        body = LandedCostCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        receipt = GoodsReceipt.objects.for_user(request.user).filter(pk=d["receipt"], company_id=company.pk).first()
        if receipt is None:
            raise ValidationFailure("Unknown receipt.", code="unknown_receipt")
        acct = lambda pk: Account.objects.unscoped().filter(pk=pk, company=company).first() if pk else None  # noqa: E731
        lc, created = svc.post_landed_cost(actor=request.user, company=company, receipt=receipt, client_key=d["client_key"], charge_type=d["charge_type"],
                                           amount=d["amount"], method=d["method"], credit_account=acct(d["credit_account"]), expense_account=acct(d["expense_account"]),
                                           description=d["description"], entry_date=d["entry_date"])
        return self._out(lc, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=LandedReasonSerializer, responses={200: LandedCostSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = LandedReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        lc = self.get_object()
        svc.reverse_landed_cost(actor=request.user, landed_cost=lc, reason=body.validated_data["reason"])
        return self._out(lc)
