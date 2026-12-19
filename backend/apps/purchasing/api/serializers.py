from rest_framework import serializers

from apps.purchasing.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
    SupplierBill,
    SupplierBillLine,
    SupplierPayment,
)
from apps.purchasing.services import bills as bill_svc
from apps.purchasing.services import orders


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = ["id", "company", "code", "name", "phone", "email", "address", "payment_terms_days", "is_active"]
        read_only_fields = ["id"]


class SupplierCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    code = serializers.CharField(max_length=30)
    name = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    email = serializers.CharField(max_length=254, required=False, allow_blank=True, default="")
    address = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    payment_terms_days = serializers.IntegerField(min_value=0, max_value=3650, required=False, default=0)


class SupplierUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200, required=False)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True)
    email = serializers.CharField(max_length=254, required=False, allow_blank=True)
    address = serializers.CharField(max_length=300, required=False, allow_blank=True)
    payment_terms_days = serializers.IntegerField(min_value=0, max_value=3650, required=False)
    is_active = serializers.BooleanField(required=False)


class OrderLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    product_name = serializers.CharField(source="variant.product.name", read_only=True)
    track_batches = serializers.BooleanField(source="variant.product.track_batches", read_only=True)
    track_expiry = serializers.BooleanField(source="variant.product.track_expiry", read_only=True)

    class Meta:
        model = PurchaseOrderLine
        fields = ["line_no", "variant", "sku", "product_name", "track_batches", "track_expiry", "quantity", "unit_cost", "received_quantity", "packaging_id", "packaging_name", "factor", "pack_quantity", "pack_unit_cost"]
        read_only_fields = fields


class OrderSerializer(serializers.ModelSerializer):
    lines = OrderLineSerializer(many=True, read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    receipt_state = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrder
        fields = ["id", "company", "branch", "reference", "status", "receipt_state", "supplier", "supplier_name", "order_date",
                  "expected_date", "memo", "total_value", "created_by", "created_at", "lines"]
        read_only_fields = fields

    def get_receipt_state(self, obj) -> str:
        return orders.receipt_state(obj)


class OrderLineInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = serializers.DecimalField(max_digits=20, decimal_places=4)
    packaging = serializers.IntegerField(required=False, allow_null=True, default=None,
                                         help_text="Pack bought; quantity and unit_cost then count packs. Omit for the base unit.")


class OrderCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    supplier = serializers.IntegerField()
    order_date = serializers.DateField()
    expected_date = serializers.DateField(required=False, allow_null=True, default=None)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = OrderLineInSerializer(many=True)


class PurchasingReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class ReceiptLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True, default=None)
    id = serializers.IntegerField(read_only=True)
    billed = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceiptLine
        fields = ["id", "line_no", "variant", "sku", "quantity", "unit_cost", "ordered_unit_cost", "batch", "batch_number", "billed", "packaging_id", "packaging_name", "factor", "pack_quantity", "pack_unit_cost"]
        read_only_fields = fields

    def get_billed(self, obj) -> str:
        """How much of this line is already on a supplier bill (so the bill form offers only what is left)."""
        return str(bill_svc.billed_quantity(obj.pk))


class ReceiptSerializer(serializers.ModelSerializer):
    lines = ReceiptLineSerializer(many=True, read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    order_reference = serializers.CharField(source="purchase_order.reference", read_only=True, default=None)
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceipt
        fields = ["id", "company", "branch", "reference", "supplier", "supplier_name", "purchase_order", "order_reference", "location",
                  "supplier_ref", "memo", "received_at", "total_value", "received_by", "created_at", "reversed", "lines"]
        read_only_fields = fields

    def get_reversed(self, obj) -> bool:
        return hasattr(obj, "reversal")


class ReceiptLineInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, allow_null=True, default=None)
    batch_number = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    expiry_on = serializers.DateField(required=False, allow_null=True, default=None)
    packaging = serializers.IntegerField(required=False, allow_null=True, default=None,
                                         help_text="Pack received; quantity and unit_cost then count packs. Omit for the base unit.")


class ReceiptCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    supplier = serializers.IntegerField()
    purchase_order = serializers.IntegerField(required=False, allow_null=True, default=None)
    location = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    received_at = serializers.DateTimeField()
    supplier_ref = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = ReceiptLineInSerializer(many=True)


class AccountsSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    inventory = serializers.IntegerField()
    grni = serializers.IntegerField()
    payable = serializers.IntegerField(required=False, allow_null=True, default=None)
    price_variance = serializers.IntegerField(required=False, allow_null=True, default=None)


class BillLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    receipt_reference = serializers.CharField(source="receipt_line.receipt.reference", read_only=True)

    class Meta:
        model = SupplierBillLine
        fields = ["line_no", "receipt_line", "receipt_reference", "variant", "sku", "quantity", "unit_cost", "receipt_unit_cost"]
        read_only_fields = fields


class PaymentSerializer(serializers.ModelSerializer):
    bill_reference = serializers.CharField(source="bill.reference", read_only=True)
    supplier_name = serializers.CharField(source="bill.supplier.name", read_only=True)
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = SupplierPayment
        fields = ["id", "company", "branch", "reference", "bill", "bill_reference", "supplier_name", "paid_from", "amount", "paid_at",
                  "payment_ref", "created_by", "created_at", "reversed"]
        read_only_fields = fields

    def get_reversed(self, obj) -> bool:
        return hasattr(obj, "reversal")


class BillSerializer(serializers.ModelSerializer):
    lines = BillLineSerializer(many=True, read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    reversed = serializers.SerializerMethodField()
    paid = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = SupplierBill
        fields = ["id", "company", "branch", "reference", "supplier", "supplier_name", "supplier_invoice_no", "invoice_date", "due_date", "memo",
                  "total", "variance_total", "created_by", "created_at", "reversed", "paid", "outstanding", "status", "lines"]
        read_only_fields = fields

    def get_reversed(self, obj) -> bool:
        return hasattr(obj, "reversal")

    def get_paid(self, obj) -> str:
        return str(bill_svc.paid_amount(obj.pk))

    def get_outstanding(self, obj) -> str:
        return "0.0000" if hasattr(obj, "reversal") else str(obj.total - bill_svc.paid_amount(obj.pk))

    def get_status(self, obj) -> str:
        if hasattr(obj, "reversal"):
            return "reversed"
        paid = bill_svc.paid_amount(obj.pk)
        return "paid" if paid >= obj.total else "part_paid" if paid > 0 else "unpaid"


class BillLineInSerializer(serializers.Serializer):
    receipt_line = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = serializers.DecimalField(max_digits=20, decimal_places=4)


class BillCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    supplier = serializers.IntegerField()
    supplier_invoice_no = serializers.CharField(max_length=100)
    invoice_date = serializers.DateField()
    client_key = serializers.CharField(max_length=64)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = BillLineInSerializer(many=True)


class PaymentCreateSerializer(serializers.Serializer):
    bill = serializers.IntegerField()
    paid_from = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=4)
    paid_at = serializers.DateField()
    payment_ref = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    client_key = serializers.CharField(max_length=64)
