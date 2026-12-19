from __future__ import annotations

from rest_framework import serializers

from apps.sales.models import Quotation, QuotationLine, SalesOrder, SalesOrderLine
from apps.sales.services import quotes as svc

LINE_FIELDS = ["line_no", "variant", "sku", "name", "quantity", "unit_price", "discount_percent", "tax_rate", "line_subtotal", "line_tax"]


class QuotationLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuotationLine
        fields = LINE_FIELDS
        read_only_fields = fields


class SalesOrderLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalesOrderLine
        fields = LINE_FIELDS
        read_only_fields = fields


class QuotationSerializer(serializers.ModelSerializer):
    lines = QuotationLineSerializer(many=True, read_only=True)
    shown_status = serializers.SerializerMethodField()
    order = serializers.SerializerMethodField()

    class Meta:
        model = Quotation
        fields = ["id", "company", "branch", "reference", "status", "shown_status", "valid_until", "customer_id", "customer_name",
                  "customer_phone", "memo", "subtotal", "tax_total", "total", "decline_reason", "order", "created_at", "lines"]
        read_only_fields = fields

    def get_shown_status(self, obj) -> str:
        return svc.shown_status(obj)

    def get_order(self, obj) -> int | None:
        o = getattr(obj, "_order_id", None)
        return o


class SalesOrderSerializer(serializers.ModelSerializer):
    lines = SalesOrderLineSerializer(many=True, read_only=True)
    quotation_reference = serializers.CharField(source="quotation.reference", read_only=True, default=None)

    class Meta:
        model = SalesOrder
        fields = ["id", "company", "branch", "reference", "status", "order_date", "promised_date", "customer_id", "customer_name",
                  "customer_phone", "memo", "subtotal", "tax_total", "total", "closing_note", "quotation", "quotation_reference",
                  "hold_reasons", "sales_rep", "created_at", "lines"]
        read_only_fields = fields


class DocLineInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4)
    unit_price = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, allow_null=True, default=None)
    discount_percent = serializers.DecimalField(max_digits=7, decimal_places=4, required=False, default=0)


class _DocBody(serializers.Serializer):
    customer_name = serializers.CharField(max_length=200)
    customer_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    customer_phone = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = DocLineInSerializer(many=True)


class QuotationWriteSerializer(_DocBody):
    valid_until = serializers.DateField()


class QuotationCreateSerializer(QuotationWriteSerializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)


class SalesOrderCreateSerializer(_DocBody):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    order_date = serializers.DateField(required=False, allow_null=True, default=None)
    promised_date = serializers.DateField(required=False, allow_null=True, default=None)
    sales_rep = serializers.IntegerField(required=False, allow_null=True, default=None)


class ConvertSerializer(serializers.Serializer):
    promised_date = serializers.DateField(required=False, allow_null=True, default=None)


class QuoteReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class NoteSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


def to_lines(items) -> list[svc.DocLineIn]:
    return [svc.DocLineIn(x["variant"], x["quantity"], x["unit_price"], x["discount_percent"]) for x in items]
