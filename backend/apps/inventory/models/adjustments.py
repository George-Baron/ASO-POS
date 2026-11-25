"""Stock adjustments: a document that must be approved before it changes stock (doc 16 step 6)."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models import WorkflowDocument
from apps.core.models.scoping import ScopedModel
from apps.core.models.tenancy import TimeStamped

REASONS = [("count_correction", "Count correction"), ("damage", "Damaged"), ("expired", "Expired"),
           ("theft", "Theft or loss"), ("found", "Found stock"), ("other", "Other (explain in the memo)")]


class StockAdjustment(WorkflowDocument):
    WORKFLOW_TYPE = "stock_adjustment"

    reference = models.CharField(max_length=40)
    reason_code = models.CharField(max_length=20, choices=REASONS)
    memo = models.CharField(max_length=500, blank=True)
    estimated_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # what the approval is asked about
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_adjustment_reference"),
            models.CheckConstraint(condition=models.Q(branch__isnull=False), name="adjustment_needs_branch"),
        ]
        indexes = [models.Index(fields=["company", "branch", "status"])]


class StockAdjustmentLine(ScopedModel):
    SCOPE_COMPANY = "adjustment__company_id"
    SCOPE_BRANCH = "adjustment__branch_id"

    adjustment = models.ForeignKey(StockAdjustment, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quantity_delta = models.DecimalField(max_digits=20, decimal_places=4)  # + found, - lost
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # gains only

    class Meta:
        ordering = ["adjustment_id", "line_no"]
        constraints = [
            models.UniqueConstraint(fields=["adjustment", "line_no"], name="uniq_adjustment_line_no"),
            models.CheckConstraint(condition=~models.Q(quantity_delta=0), name="adjustment_line_nonzero"),
        ]


class InventoryAccounts(ScopedModel, TimeStamped):
    """Ledger accounts stock adjustments post to. One row per company."""

    SCOPE_COMPANY = "company_id"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    inventory = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    adjustment = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")  # gain/loss account
