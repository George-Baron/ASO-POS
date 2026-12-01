"""Putaway rules: which bin an item belongs in, and how much of it the bin may hold."""

from __future__ import annotations

from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class PutawayRule(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    priority = models.PositiveIntegerField(default=10)  # lower is tried first
    max_quantity = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # most of this item the bin may hold; blank = no limit

    class Meta:
        ordering = ["branch_id", "variant_id", "priority", "id"]
        constraints = [models.UniqueConstraint(fields=["variant", "location"], name="uniq_putaway_variant_location"),
                       models.CheckConstraint(condition=models.Q(max_quantity__isnull=True) | models.Q(max_quantity__gt=0), name="putaway_max_positive")]
