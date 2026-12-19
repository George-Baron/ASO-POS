"""Purchase requisitions (what we want to buy) and returns to supplier (what we send back)."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import ScopedModel, TimeStamped


class Requisition(ScopedModel, TimeStamped):
    """A request to buy. It is never a purchase order and never becomes one by itself; buyers raise the order from it."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    status = models.CharField(max_length=10, default="open")  # open | cancelled | ordered
    note = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=20, default="manual")  # manual | replenishment
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    purchase_order = models.ForeignKey("purchasing.PurchaseOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # set by a person, once an order is raised

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_requisition_client_key"),
                       models.UniqueConstraint(fields=["company", "reference"], name="uniq_requisition_reference")]


class RequisitionLine(ScopedModel):
    SCOPE_COMPANY = "requisition__company_id"
    SCOPE_BRANCH = "requisition__branch_id"

    requisition = models.ForeignKey(Requisition, on_delete=models.PROTECT, related_name="lines")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)  # base units
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="requisition_qty_positive"),
                       models.UniqueConstraint(fields=["requisition", "variant"], name="uniq_requisition_variant")]


class SupplierReturn(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    receipt = models.ForeignKey("purchasing.GoodsReceipt", on_delete=models.PROTECT, related_name="supplier_returns")
    supplier = models.ForeignKey("purchasing.Supplier", on_delete=models.PROTECT, related_name="+")
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    reason = models.CharField(max_length=500)
    returned_at = models.DateTimeField()
    credit_status = models.CharField(max_length=16, default="credit_expected")  # the supplier's credit note is expected; matching it is a later step
    total_value = models.DecimalField(max_digits=20, decimal_places=4)  # stock value that left, at cost
    returned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_supplier_return_client_key"),
                       models.UniqueConstraint(fields=["company", "reference"], name="uniq_supplier_return_reference")]


class SupplierReturnLine(AppendOnlyModel):
    SCOPE_COMPANY = "supplier_return__company_id"
    SCOPE_BRANCH = "supplier_return__branch_id"

    supplier_return = models.ForeignKey(SupplierReturn, on_delete=models.PROTECT, related_name="lines")
    receipt_line = models.ForeignKey("purchasing.GoodsReceiptLine", on_delete=models.PROTECT, related_name="returns")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)  # base units
    cost_amount = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="supplier_return_qty_positive")]
