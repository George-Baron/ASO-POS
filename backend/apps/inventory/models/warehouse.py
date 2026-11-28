"""Warehouse operations: stock transfers between locations (putaway, re-binning) and cycle counts."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel

TRANSFER_REASONS = [("putaway", "Putaway from receiving"), ("rebin", "Move to another bin"), ("replenish", "Replenish a pick location"),
                    ("other", "Other (explain in the memo)")]


class StockTransfer(ScopedModel):
    """A move of stock between locations of one branch. Cost-neutral; undone only by a reversal."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    reason_code = models.CharField(max_length=12, choices=TRANSFER_REASONS)
    memo = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, default="posted")  # posted | reversed
    move = models.OneToOneField("inventory.StockMove", on_delete=models.PROTECT, related_name="+")
    reversed_reason = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "client_key"], name="uniq_transfer_key"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_transfer_reference"),
            models.CheckConstraint(condition=models.Q(status__in=["posted", "reversed"]), name="transfer_status_valid"),
        ]


class StockTransferLine(ScopedModel):
    SCOPE_COMPANY = "transfer__company_id"
    SCOPE_BRANCH = "transfer__branch_id"

    transfer = models.ForeignKey(StockTransfer, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    from_location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    to_location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        ordering = ["transfer_id", "line_no"]
        constraints = [
            models.UniqueConstraint(fields=["transfer", "line_no"], name="uniq_transfer_line_no"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="transfer_line_positive"),
            models.CheckConstraint(condition=~models.Q(from_location=models.F("to_location")), name="transfer_line_moves"),
        ]


class CycleCount(ScopedModel):
    """A count of one location. Expected quantities are frozen when the count opens; the counts typed in are compared with them."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    status = models.CharField(max_length=10, default="open")  # open | closed | cancelled
    blind = models.BooleanField(default=True)  # hide the expected quantities from whoever is counting
    memo = models.CharField(max_length=500, blank=True)
    adjustment = models.ForeignKey("inventory.StockAdjustment", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    closing_note = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "client_key"], name="uniq_count_key"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_count_reference"),
            models.CheckConstraint(condition=models.Q(status__in=["open", "closed", "cancelled"]), name="count_status_valid"),
            # at most one open count per location: two counters cannot disagree about the same shelf
            models.UniqueConstraint(fields=["location"], condition=models.Q(status="open"), name="one_open_count_per_location"),
        ]


class CycleCountLine(ScopedModel):
    SCOPE_COMPANY = "count__company_id"
    SCOPE_BRANCH = "count__branch_id"

    count = models.ForeignKey(CycleCount, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    expected = models.DecimalField(max_digits=20, decimal_places=4)
    counted = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)

    class Meta:
        ordering = ["count_id", "line_no"]
        constraints = [
            models.UniqueConstraint(fields=["count", "line_no"], name="uniq_count_line_no"),
            models.UniqueConstraint(fields=["count", "variant", "batch"], nulls_distinct=False, name="uniq_count_item"),
            models.CheckConstraint(condition=models.Q(counted__isnull=True) | models.Q(counted__gte=0), name="count_not_negative"),
        ]


class BranchTransfer(ScopedModel):
    """Stock sent from one branch to another. It sits in a transit location of the receiving branch until it is received."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "from_branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    from_branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    to_branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    transit_location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=10, default="in_transit")  # in_transit | received
    memo = models.CharField(max_length=500, blank=True)
    ship_move = models.OneToOneField("inventory.StockMove", on_delete=models.PROTECT, related_name="+")
    closing_note = models.CharField(max_length=500, blank=True)
    shipped_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    shipped_at = models.DateTimeField(auto_now_add=True)
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "client_key"], name="uniq_branch_transfer_key"),
            models.UniqueConstraint(fields=["company", "reference"], name="uniq_branch_transfer_reference"),
            models.CheckConstraint(condition=models.Q(status__in=["in_transit", "received"]), name="branch_transfer_status_valid"),
            models.CheckConstraint(condition=~models.Q(from_branch=models.F("to_branch")), name="branch_transfer_between_branches"),
        ]


class BranchTransferLine(ScopedModel):
    SCOPE_COMPANY = "transfer__company_id"
    SCOPE_BRANCH = "transfer__from_branch_id"

    transfer = models.ForeignKey(BranchTransfer, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    from_location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    received = models.DecimalField(max_digits=20, decimal_places=4, default=0)

    class Meta:
        ordering = ["transfer_id", "line_no"]
        constraints = [
            models.UniqueConstraint(fields=["transfer", "line_no"], name="uniq_branch_transfer_line_no"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="branch_transfer_line_positive"),
            models.CheckConstraint(condition=models.Q(received__gte=0) & models.Q(received__lte=models.F("quantity")), name="branch_transfer_received_in_range"),
        ]


class BranchTransferReceipt(ScopedModel):
    """One line of one receiving round: how much of a sent line went into which bin."""

    SCOPE_COMPANY = "transfer__company_id"
    SCOPE_BRANCH = "transfer__to_branch_id"

    transfer = models.ForeignKey(BranchTransfer, on_delete=models.PROTECT, related_name="receipts")
    line = models.ForeignKey(BranchTransferLine, on_delete=models.PROTECT, related_name="receipts")
    client_key = models.CharField(max_length=64)
    location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    move = models.ForeignKey("inventory.StockMove", on_delete=models.PROTECT, related_name="+")
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="branch_transfer_receipt_positive")]
