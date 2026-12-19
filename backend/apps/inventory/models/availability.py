"""Reservations, holds, allocations and recalls (doc 31).

Everything here is an append-only event: a reservation is made by a ``reserve`` event and ended by a ``release`` or
``consume`` event; a hold is made by a ``hold`` event and ended by a ``release`` event. Nothing is edited or deleted.
Quantities are always BASE units.  available = on hand - reserved - held (expired batches count as nothing).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import ScopedModel, TimeStamped

HOLD_REASONS = [("inspection", "Waiting for inspection"), ("quarantine", "Quarantine"), ("recall", "Recall"), ("damage", "Damaged, waiting a decision"), ("other", "Other")]


class StockReservationEvent(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # null = any batch
    source_type = models.CharField(max_length=40)  # sales_order, web_order, transfer ...
    source_id = models.CharField(max_length=64)
    kind = models.CharField(max_length=8)  # reserve | release | consume
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["branch", "variant"]), models.Index(fields=["company", "source_type", "source_id"])]
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="reservation_qty_positive"),
                       models.CheckConstraint(condition=models.Q(kind__in=["reserve", "release", "consume"]), name="reservation_kind_known")]


class StockHoldEvent(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    hold_ref = models.CharField(max_length=40)  # ties a release to its hold
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey("core.StockLocation", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # null = anywhere in the branch
    kind = models.CharField(max_length=8)  # hold | release
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    reason_code = models.CharField(max_length=12, choices=HOLD_REASONS)
    note = models.CharField(max_length=500, blank=True)  # a release always carries the reason it was released
    recall = models.ForeignKey("inventory.Recall", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    value = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # cost value of a release, what the second-person limit looks at
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["branch", "variant"]), models.Index(fields=["company", "hold_ref"])]
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="hold_qty_positive"),
                       models.CheckConstraint(condition=models.Q(kind__in=["hold", "release"]), name="hold_kind_known")]


class StockAllocation(AppendOnlyModel):
    """Which bin and batch a pick takes its stock from. Recorded when the allocation is made; it moves no stock."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    source_type = models.CharField(max_length=40)
    source_id = models.CharField(max_length=64)
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    method = models.CharField(max_length=4)  # fefo | fifo
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "source_type", "source_id"])]


class Recall(ScopedModel):
    SCOPE_COMPANY = "company_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    reason = models.CharField(max_length=500)
    status = models.CharField(max_length=8, default="open")  # open | closed
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closing_note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="uniq_recall_reference")]


class RecallBatch(ScopedModel):
    SCOPE_COMPANY = "recall__company_id"

    recall = models.ForeignKey(Recall, on_delete=models.PROTECT, related_name="batches")
    batch = models.ForeignKey("catalog.Batch", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["recall", "batch"], name="uniq_recall_batch")]


class InventorySettings(ScopedModel, TimeStamped):
    """One row per company. ``hold_release_limit``: releasing held stock worth more than this (at cost) needs a second person.
    Empty means no limit is enforced."""

    SCOPE_COMPANY = "company_id"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    hold_release_limit = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
