"""Purchasing (stage 1C-lite): suppliers, purchase orders (approved before use) and goods receipts (append-only)."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models import WorkflowDocument
from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import ScopedModel, TimeStamped


class Supplier(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"  # branch staff can see the company's suppliers

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)  # stored upper-case
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40, blank=True)
    email = models.CharField(max_length=254, blank=True)
    address = models.CharField(max_length=300, blank=True)
    payment_terms_days = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="uniq_supplier_code"),
                       models.CheckConstraint(condition=~models.Q(name=""), name="supplier_name_not_blank")]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class PurchasingAccounts(ScopedModel, TimeStamped):
    """Ledger accounts a goods receipt posts to: debit inventory, credit goods-received-not-invoiced (an accrual)."""

    SCOPE_COMPANY = "company_id"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    inventory = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    grni = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    # Supplier bills: what we owe suppliers, and where a price that differs from the receipt is booked. Both are optional
    # until bills are used.
    payable = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    price_variance = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")


class PurchaseOrder(WorkflowDocument):
    WORKFLOW_TYPE = "purchase_order"

    reference = models.CharField(max_length=40)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="+")
    order_date = models.DateField()
    expected_date = models.DateField(null=True, blank=True)
    memo = models.CharField(max_length=500, blank=True)
    total_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # what the approval is asked about
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_po_reference"),
                       models.CheckConstraint(condition=models.Q(branch__isnull=False), name="po_needs_branch")]
        indexes = [models.Index(fields=["company", "branch", "status"])]


class PurchaseOrderLine(ScopedModel):
    SCOPE_COMPANY = "order__company_id"
    SCOPE_BRANCH = "order__branch_id"

    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4)
    received_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    # Packaging snapshot. quantity/unit_cost above stay in BASE units (the stock ledger's unit); these keep what was typed.
    packaging_id = models.BigIntegerField(null=True, blank=True)  # plain id; null = bought by the base unit
    packaging_name = models.CharField(max_length=80, blank=True)
    factor = models.DecimalField(max_digits=20, decimal_places=4, default=1)
    pack_quantity = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    pack_unit_cost = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)

    class Meta:
        ordering = ["order_id", "line_no"]
        constraints = [models.UniqueConstraint(fields=["order", "line_no"], name="uniq_po_line_no"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0), name="po_line_qty_positive"),
                       models.CheckConstraint(condition=models.Q(unit_cost__gte=0), name="po_line_cost_nonneg"),
                       models.CheckConstraint(condition=models.Q(received_quantity__gte=0) & models.Q(received_quantity__lte=models.F("quantity")),
                                              name="po_line_received_within_ordered")]


class GoodsReceipt(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="+")
    purchase_order = models.ForeignKey(PurchaseOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="receipts")
    location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    client_key = models.CharField(max_length=64)  # makes a retried or replayed submission safe
    request_hash = models.CharField(max_length=64)
    supplier_ref = models.CharField(max_length=100, blank=True)  # the supplier's delivery note or invoice number
    memo = models.CharField(max_length=500, blank=True)
    received_at = models.DateTimeField()
    total_value = models.DecimalField(max_digits=20, decimal_places=4)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_receipt_client_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_receipt_reference")]
        indexes = [models.Index(fields=["company", "branch", "received_at"])]


class GoodsReceiptLine(AppendOnlyModel):
    SCOPE_COMPANY = "receipt__company_id"
    SCOPE_BRANCH = "receipt__branch_id"

    receipt = models.ForeignKey(GoodsReceipt, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4)
    ordered_unit_cost = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # what the order said, for variance
    # Packaging snapshot. quantity/unit_cost above stay in BASE units (the stock ledger's unit); these keep what was typed.
    packaging_id = models.BigIntegerField(null=True, blank=True)  # plain id; null = bought by the base unit
    packaging_name = models.CharField(max_length=80, blank=True)
    factor = models.DecimalField(max_digits=20, decimal_places=4, default=1)
    pack_quantity = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    pack_unit_cost = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["receipt_id", "line_no"]
        constraints = [models.UniqueConstraint(fields=["receipt", "line_no"], name="uniq_receipt_line_no"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0), name="receipt_line_qty_positive")]


class GoodsReceiptReversal(AppendOnlyModel):
    SCOPE_COMPANY = "receipt__company_id"
    SCOPE_BRANCH = "receipt__branch_id"

    receipt = models.OneToOneField(GoodsReceipt, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class SupplierBill(AppendOnlyModel):
    """What a supplier charged for goods already received. Matched line by line to receipt lines (quantity cannot exceed what
    was received and not yet billed; a price that differs from the receipt needs a separate permission). Never edited: a
    mistake is undone by ``SupplierBillReversal``."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="+")
    supplier_invoice_no = models.CharField(max_length=100)  # the supplier's own number; one bill per number per supplier
    invoice_date = models.DateField()
    due_date = models.DateField()
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    memo = models.CharField(max_length=500, blank=True)
    total = models.DecimalField(max_digits=20, decimal_places=4)  # what we owe the supplier
    variance_total = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # invoiced less receipt cost (+ = dearer)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_bill_client_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_bill_reference"),
                       models.UniqueConstraint(Lower("supplier_invoice_no"), "company", "supplier", name="uniq_bill_supplier_invoice"),
                       models.CheckConstraint(condition=models.Q(total__gt=0), name="bill_total_positive")]
        indexes = [models.Index(fields=["company", "supplier", "due_date"])]


class SupplierBillLine(AppendOnlyModel):
    SCOPE_COMPANY = "bill__company_id"
    SCOPE_BRANCH = "bill__branch_id"

    bill = models.ForeignKey(SupplierBill, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    receipt_line = models.ForeignKey(GoodsReceiptLine, on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4)  # as invoiced
    receipt_unit_cost = models.DecimalField(max_digits=20, decimal_places=4)  # as received, for the variance

    class Meta:
        ordering = ["bill_id", "line_no"]
        constraints = [models.UniqueConstraint(fields=["bill", "line_no"], name="uniq_bill_line_no"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0), name="bill_line_qty_positive")]


class SupplierBillReversal(AppendOnlyModel):
    SCOPE_COMPANY = "bill__company_id"
    SCOPE_BRANCH = "bill__branch_id"

    bill = models.OneToOneField(SupplierBill, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class SupplierPayment(AppendOnlyModel):
    """Money paid to a supplier against one bill (part or all). Debits what we owe, credits the cash or bank account paid from."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    bill = models.ForeignKey(SupplierBill, on_delete=models.PROTECT, related_name="payments")
    paid_from = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    paid_at = models.DateField()
    payment_ref = models.CharField(max_length=100, blank=True)  # transfer or cheque number
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_payment_client_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_payment_reference"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="payment_amount_positive")]


class SupplierPaymentReversal(AppendOnlyModel):
    SCOPE_COMPANY = "payment__company_id"
    SCOPE_BRANCH = "payment__branch_id"

    payment = models.OneToOneField(SupplierPayment, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
