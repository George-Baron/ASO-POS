from __future__ import annotations

from rest_framework import serializers

from apps.core.api.serializers import ScopedPKField
from apps.core.models import Branch, Company, StockLocation
from apps.sales.models import (
    Device,
    RejectedSale,
    Sale,
    SaleLine,
    SalePayment,
    SaleReturn,
    SaleReturnLine,
    Shift,
    Terminal,
)
from apps.sales.models.sales import METHODS


class TerminalSerializer(serializers.ModelSerializer):
    company = ScopedPKField(queryset=Company.objects)
    branch = ScopedPKField(queryset=Branch.objects)
    stock_location = ScopedPKField(queryset=StockLocation.objects)

    class Meta:
        model = Terminal
        fields = ["id", "company", "branch", "stock_location", "code", "name", "is_active", "created_at"]
        read_only_fields = ["id", "created_at", "is_active"]
        validators: list = []


class SaleLineInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4)
    unit_price = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, allow_null=True, default=None)
    tax_rate = serializers.DecimalField(max_digits=7, decimal_places=4, required=False, default=0)
    discount_percent = serializers.DecimalField(max_digits=7, decimal_places=4, required=False, default=0)


class PaymentInSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=METHODS)
    amount = serializers.DecimalField(max_digits=20, decimal_places=4)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class SaleInSerializer(serializers.Serializer):
    terminal = serializers.IntegerField()
    client_txn_id = serializers.CharField(max_length=64)
    sold_at = serializers.DateTimeField()
    lines = SaleLineInSerializer(many=True)
    payments = PaymentInSerializer(many=True)


class SaleLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    returnable = serializers.SerializerMethodField(help_text="Quantity that can still be returned; only filled when looking up a single receipt.")

    def get_returnable(self, o) -> str | None:
        if not self.context.get("with_returnable"):
            return None
        from apps.sales.services.returns import returned_quantities
        cache = self.context.setdefault("_returned", {})
        if o.sale_id not in cache:
            cache[o.sale_id] = returned_quantities(o.sale_id)
        return str(o.quantity - cache[o.sale_id].get(o.pk, 0))

    class Meta:
        model = SaleLine
        fields = ["id", "line_no", "variant", "sku", "returnable", "quantity", "unit_price", "tax_rate", "discount_percent", "net_amount", "tax_amount", "list_price",
                  "price_source", "price_differs"]


class SalePaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalePayment
        fields = ["method", "amount", "reference"]


class SaleSerializer(serializers.ModelSerializer):
    lines = SaleLineSerializer(many=True, read_only=True)
    payments = SalePaymentSerializer(many=True, read_only=True)

    class Meta:
        model = Sale
        fields = ["id", "company", "branch", "terminal", "client_txn_id", "receipt_no", "sold_at", "cashier", "currency",
                  "subtotal", "tax_total", "total", "created_at", "lines", "payments"]


class DeviceSerializer(serializers.ModelSerializer):
    terminal_code = serializers.CharField(source="terminal.code", read_only=True)
    status = serializers.SerializerMethodField()
    token_prefix = serializers.SerializerMethodField()

    class Meta:
        model = Device
        fields = ["id", "company", "branch", "terminal", "terminal_code", "kind", "name", "serial", "app_version", "status",
                  "token_prefix", "last_seen_at", "revoked_at", "revoke_reason", "created_at"]
        read_only_fields = fields

    def get_status(self, obj) -> str:
        return "revoked" if obj.revoked_at else "active"

    def get_token_prefix(self, obj) -> str:
        live = [t for t in obj.tokens.all() if t.revoked_at is None]
        return live[0].prefix if live else ""


class DeviceRegisterSerializer(serializers.Serializer):
    terminal = serializers.IntegerField()
    kind = serializers.CharField(max_length=10)
    name = serializers.CharField(max_length=100)
    serial = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    expires_at = serializers.DateTimeField(required=False, allow_null=True, default=None)


class DeviceReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class DeviceSelfSerializer(serializers.ModelSerializer):
    terminal_code = serializers.CharField(source="terminal.code", read_only=True)

    class Meta:
        model = Device
        fields = ["id", "kind", "name", "company", "branch", "terminal", "terminal_code", "app_version", "last_seen_at"]
        read_only_fields = ["id", "kind", "name", "company", "branch", "terminal", "terminal_code", "last_seen_at"]


class SyncSaleInSerializer(serializers.Serializer):
    client_txn_id = serializers.CharField(max_length=64)
    sold_at = serializers.DateTimeField()
    cashier = serializers.IntegerField()
    customer = serializers.IntegerField(required=False, allow_null=True)
    lines = SaleLineInSerializer(many=True)
    payments = PaymentInSerializer(many=True)


class SyncSalesBatchSerializer(serializers.Serializer):
    sales = SyncSaleInSerializer(many=True, allow_empty=False, max_length=100)


class CashierPinSetSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    user = serializers.IntegerField()
    pin = serializers.CharField(write_only=True, max_length=20, trim_whitespace=False)


class CashierRefSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    user = serializers.IntegerField()


class CashierLoginSerializer(serializers.Serializer):
    cashier = serializers.IntegerField()
    pin = serializers.CharField(write_only=True, max_length=20, trim_whitespace=False)


class VoidSaleSerializer(serializers.Serializer):
    client_txn_id = serializers.CharField(max_length=64)
    cashier = serializers.IntegerField()
    manager = serializers.IntegerField()
    pin = serializers.CharField(write_only=True, max_length=20, trim_whitespace=False)
    reason = serializers.CharField(max_length=500)
    client_key = serializers.CharField(max_length=64)


class SyncShiftEventSerializer(serializers.Serializer):
    event = serializers.ChoiceField(choices=["open", "close"])
    client_shift_id = serializers.CharField(max_length=64)
    cashier = serializers.IntegerField()
    at = serializers.DateTimeField()
    opening_float = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, coerce_to_string=True)
    counted_cash = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, coerce_to_string=True)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")

    def validate(self, attrs):
        need = "opening_float" if attrs["event"] == "open" else "counted_cash"
        if need not in attrs:
            raise serializers.ValidationError({need: "This field is required."})
        return attrs


class SyncShiftsBatchSerializer(serializers.Serializer):
    events = SyncShiftEventSerializer(many=True, allow_empty=False, max_length=100)


class ShiftSerializer(serializers.ModelSerializer):
    terminal_code = serializers.CharField(source="terminal.code", read_only=True)
    cashier_name = serializers.CharField(source="cashier.full_name", read_only=True)
    status = serializers.SerializerMethodField()
    expected_now = serializers.SerializerMethodField()

    class Meta:
        model = Shift
        fields = ["id", "company", "branch", "terminal", "terminal_code", "cashier", "cashier_name", "opened_at", "opening_float",
                  "closed_at", "counted_cash", "expected_cash", "variance", "expected_now", "close_note", "status"]
        read_only_fields = fields

    def get_status(self, o) -> str:
        return "open" if o.closed_at is None else "closed"

    def get_expected_now(self, o) -> str:
        from django.utils import timezone

        from apps.sales.services.shifts import cash_taken
        return str(o.opening_float + cash_taken(o.terminal_id, o.opened_at, o.closed_at or timezone.now()))


class ReturnLineInSerializer(serializers.Serializer):
    sale_line = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4, coerce_to_string=True)


class ReturnCreateSerializer(serializers.Serializer):
    sale = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    reason = serializers.CharField(max_length=500)
    refund_method = serializers.ChoiceField(choices=["cash", "bank"])
    lines = ReturnLineInSerializer(many=True, allow_empty=False, max_length=200)


class SalesReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class ReturnLineSerializer(serializers.ModelSerializer):
    line_no = serializers.IntegerField(source="sale_line.line_no", read_only=True)
    sku = serializers.CharField(source="sale_line.variant.sku", read_only=True)
    product_name = serializers.CharField(source="sale_line.variant.product.name", read_only=True)

    class Meta:
        model = SaleReturnLine
        fields = ["id", "sale_line", "line_no", "sku", "product_name", "quantity", "net_amount", "tax_amount"]
        read_only_fields = fields


class ReturnSerializer(serializers.ModelSerializer):
    lines = ReturnLineSerializer(many=True, read_only=True)
    receipt_no = serializers.CharField(source="sale.receipt_no", read_only=True)

    class Meta:
        model = SaleReturn
        fields = ["id", "company", "branch", "reference", "sale", "receipt_no", "status", "reason", "refund_method", "subtotal", "tax_total",
                  "total_value", "cost_total", "created_by", "created_at", "completed_by", "completed_at", "lines"]
        read_only_fields = fields


class SalesSettingsSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    max_discount_percent = serializers.DecimalField(max_digits=7, decimal_places=4, coerce_to_string=True, required=False)
    receipt_header = serializers.CharField(max_length=300, required=False, allow_blank=True)
    receipt_footer = serializers.CharField(max_length=300, required=False, allow_blank=True)
    vat_enabled = serializers.BooleanField(required=False)
    vat_rate = serializers.DecimalField(max_digits=7, decimal_places=4, coerce_to_string=True, required=False)


class PostingAccountsSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    cash = serializers.IntegerField()
    bank = serializers.IntegerField()
    revenue = serializers.IntegerField()
    vat_payable = serializers.IntegerField()
    cogs = serializers.IntegerField()
    inventory = serializers.IntegerField()


class RejectedSaleSerializer(serializers.ModelSerializer):
    terminal_code = serializers.CharField(source="terminal.code", read_only=True)
    cashier_name = serializers.SerializerMethodField()

    def get_cashier_name(self, o) -> str | None:
        from apps.core.models import User
        u = User.objects.filter(pk=o.cashier_id_sent).first()
        return u.full_name if u else None

    class Meta:
        model = RejectedSale
        fields = ["id", "company", "branch", "terminal", "terminal_code", "client_txn_id", "cashier_id_sent", "cashier_name", "sold_at", "paid_total",
                  "payload", "code", "detail", "attempts", "first_rejected_at", "last_rejected_at", "status", "resolved_at", "resolved_by", "resolution_note"]
        read_only_fields = fields
