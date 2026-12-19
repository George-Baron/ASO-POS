"""Reorder levels: the least of an item a branch wants on hand before it counts as low."""

from __future__ import annotations

from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class ReorderLevel(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    min_quantity = models.DecimalField(max_digits=20, decimal_places=4)  # low when on hand is at or below this
    lead_time_days = models.PositiveIntegerField(default=0)  # days from ordering to receiving, used by replenishment suggestions
    reorder_quantity = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # how much to buy when low (a hint, not an order)

    class Meta:
        ordering = ["branch_id", "variant_id"]
        constraints = [models.UniqueConstraint(fields=["branch", "variant"], name="uniq_reorder_level"),
                       models.CheckConstraint(condition=models.Q(min_quantity__gte=0), name="reorder_min_not_negative")]
