from __future__ import annotations

from rest_framework import serializers

from apps.sales.models import CustomerReceipt, SalesInvoice, SalesInvoiceLine
from apps.sales.services import receivables as svc


class SalesInvoiceLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalesInvoiceLine
        fields = ["line_no", "sku", "name", "quantity", "unit_price", "discount_percent", "tax_rate", "line_subtotal", "line_tax"]
        read_only_fields = fields


class SalesInvoiceSerializer(serializers.ModelSerializer):
    lines = SalesInvoiceLineSerializer(many=True, read_only=True)
    order_reference = serializers.CharField(source="order.reference", read_only=True)
    reversed = serializers.SerializerMethodField()
    paid = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = SalesInvoice
        fields = ["id", "company", "branch", "reference", "order", "order_reference", "customer_id", "customer_name", "invoice_date", "due_date",
                  "memo", "subtotal", "tax_total", "total", "created_at", "reversed", "paid", "outstanding", "status", "lines"]
        read_only_fields = fields

    def get_reversed(self, obj) -> bool:
        return hasattr(obj, "reversal")

    def get_paid(self, obj) -> str:
        return str(svc.paid_amount(obj.pk))

    def get_outstanding(self, obj) -> str:
        return "0.0000" if hasattr(obj, "reversal") else str(obj.total - svc.paid_amount(obj.pk))

    def get_status(self, obj) -> str:
        if hasattr(obj, "reversal"):
            return "reversed"
        paid = svc.paid_amount(obj.pk)
        return "paid" if paid >= obj.total else "part_paid" if paid > 0 else "unpaid"


class SalesInvoiceCreateSerializer(serializers.Serializer):
    order = serializers.IntegerField()
    invoice_date = serializers.DateField()
    terms_days = serializers.IntegerField(min_value=0, max_value=svc.MAX_TERMS)
    client_key = serializers.CharField(max_length=64)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class CustomerReceiptSerializer(serializers.ModelSerializer):
    invoice_reference = serializers.CharField(source="invoice.reference", read_only=True)
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = CustomerReceipt
        fields = ["id", "reference", "invoice", "invoice_reference", "deposited_to", "amount", "received_at", "payment_ref", "created_at", "reversed"]
        read_only_fields = fields

    def get_reversed(self, obj) -> bool:
        return hasattr(obj, "reversal")


class CustomerReceiptCreateSerializer(serializers.Serializer):
    invoice = serializers.IntegerField()
    deposited_to = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=4)
    received_at = serializers.DateField()
    payment_ref = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    client_key = serializers.CharField(max_length=64)


class ReceivablesReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class ReceivableAccountSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    account = serializers.IntegerField()
