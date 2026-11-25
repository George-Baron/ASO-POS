"""Purchasing (stage 1C-lite): suppliers, purchase orders (approved before use) and goods receipts (append-only)."""

from __future__ import annotations

from django.conf import settings
from django.db import models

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
