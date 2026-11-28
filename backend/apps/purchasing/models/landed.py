"""Landed cost: freight, duty and clearing charges added to the cost of goods already received."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.appendonly import AppendOnlyModel

CHARGES = [("freight", "Freight"), ("duty", "Import duty"), ("clearing", "Clearing and port charges"), ("insurance", "Insurance"), ("other", "Other")]
METHODS = [("value", "By value of each line"), ("quantity", "By quantity of each line")]


class LandedCost(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    receipt = models.ForeignKey("purchasing.GoodsReceipt", on_delete=models.PROTECT, related_name="landed_costs")
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    charge_type = models.CharField(max_length=12, choices=CHARGES)
    description = models.CharField(max_length=300, blank=True)
    method = models.CharField(max_length=10, choices=METHODS)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    credit_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    expense_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    inventory_value = models.DecimalField(max_digits=20, decimal_places=4)  # added to stock on hand
    expensed_value = models.DecimalField(max_digits=20, decimal_places=4)  # belongs to stock already sold or moved
    entry_date = models.DateField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "client_key"], name="uniq_landed_cost_key"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_landed_cost_reference"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="landed_cost_positive"),
            models.CheckConstraint(condition=models.Q(inventory_value__gte=0, expensed_value__gte=0), name="landed_cost_parts_not_negative"),
        ]


class LandedCostLine(AppendOnlyModel):
    SCOPE_COMPANY = "landed_cost__company_id"
    SCOPE_BRANCH = "landed_cost__branch_id"

    landed_cost = models.ForeignKey(LandedCost, on_delete=models.PROTECT, related_name="lines")
    receipt_line = models.ForeignKey("purchasing.GoodsReceiptLine", on_delete=models.PROTECT, related_name="+")
    allocated = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        ordering = ["landed_cost_id", "receipt_line_id"]


class LandedCostLayerChange(AppendOnlyModel):
    """What the cost of one stock layer was before and after, so a reversal can restore it exactly."""

    SCOPE_COMPANY = "landed_cost__company_id"
    SCOPE_BRANCH = "landed_cost__branch_id"

    landed_cost = models.ForeignKey(LandedCost, on_delete=models.PROTECT, related_name="layer_changes")
    layer = models.ForeignKey("inventory.StockLayer", on_delete=models.PROTECT, related_name="+")
    old_unit_cost = models.DecimalField(max_digits=20, decimal_places=4)
    new_unit_cost = models.DecimalField(max_digits=20, decimal_places=4)
    remaining_at_post = models.DecimalField(max_digits=20, decimal_places=4)


class LandedCostReversal(AppendOnlyModel):
    SCOPE_COMPANY = "landed_cost__company_id"
    SCOPE_BRANCH = "landed_cost__branch_id"

    landed_cost = models.OneToOneField(LandedCost, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
