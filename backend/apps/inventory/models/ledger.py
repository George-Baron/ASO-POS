"""Stock ledger models (architecture §4.6, doc 16 step 3).

``StockMove`` / ``StockMoveLine`` / ``StockLayerConsumption`` are append-only (ORM guard here, database trigger in
the migration). ``StockQuant`` and ``StockLayer`` are projections maintained in the same transaction as the move.
Money is NUMERIC(20,4).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models import ScopedModel
from apps.core.models.appendonly import AppendOnlyModel

MOVE_TYPES = [("receipt", "Receipt"), ("issue", "Issue"), ("transfer", "Transfer"), ("adjustment", "Adjustment"),
              ("reversal", "Reversal")]


class StockMove(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")  # the branch that owns the document
    reference = models.CharField(max_length=40)
    move_type = models.CharField(max_length=12, choices=MOVE_TYPES)
    source_type = models.CharField(max_length=40)  # the business document that caused the move (sale, purchase_receipt...)
    source_id = models.CharField(max_length=64)
    kind = models.CharField(max_length=20, default="main")  # lets one document post more than one move
    request_hash = models.CharField(max_length=64)
    reverses = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversal")
    memo = models.CharField(max_length=500, blank=True)
    posted_at = models.DateTimeField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "source_type", "source_id", "kind"], name="uniq_move_per_source"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_move_reference"),
            models.CheckConstraint(condition=~models.Q(source_type="") & ~models.Q(source_id=""),
                                   name="move_needs_source_reference"),  # architecture C3: no move without a reference
        ]
        indexes = [models.Index(fields=["branch", "posted_at"])]


class StockMoveLine(AppendOnlyModel):
    SCOPE_COMPANY = "move__company_id"
    SCOPE_BRANCH = "move__branch_id"

    move = models.ForeignKey(StockMove, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    from_location = models.ForeignKey("core.StockLocation", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    to_location = models.ForeignKey("core.StockLocation", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4)
    cost_amount = models.DecimalField(max_digits=20, decimal_places=4)  # total cost of the units moved
    cost_estimated = models.BooleanField(default=False)  # some units were costed at an estimate (negative stock)
    touched_debt = models.BooleanField(default=False)  # created or settled negative-stock debt: cannot be reversed

    class Meta:
        ordering = ["move_id", "line_no"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="line_quantity_positive"),
            models.CheckConstraint(condition=models.Q(from_location__isnull=False) | models.Q(to_location__isnull=False),
                                   name="line_has_a_location"),
            models.UniqueConstraint(fields=["move", "line_no"], name="uniq_line_no"),
        ]
        indexes = [models.Index(fields=["variant"])]


class StockQuant(ScopedModel):
    """Derived projection: quantity on hand per (location, variant, batch). Never written outside ``post_move``."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch = models.ForeignKey("catalog.Batch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["location", "variant", "batch"], nulls_distinct=False,
                                               name="uniq_quant")]
        indexes = [models.Index(fields=["branch", "variant"])]


class StockLayer(ScopedModel):
    """FIFO cost layer per branch and variant. ``remaining`` is the quantity still unissued; a debt layer
    (negative stock) carries a negative ``remaining`` until later receipts settle it."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    received_at = models.DateTimeField()
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4)
    quantity_in = models.DecimalField(max_digits=20, decimal_places=4)
    remaining = models.DecimalField(max_digits=20, decimal_places=4)
    is_debt = models.BooleanField(default=False)
    source_line = models.ForeignKey(StockMoveLine, null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity_in__gt=0), name="layer_quantity_in_positive"),
            models.CheckConstraint(
                condition=(models.Q(is_debt=True, remaining__lte=0)
                           | models.Q(is_debt=False, remaining__gte=0, remaining__lte=models.F("quantity_in"))),
                name="layer_remaining_in_range"),
        ]
        indexes = [models.Index(fields=["branch", "variant", "received_at", "id"])]


class StockLayerConsumption(AppendOnlyModel):
    SCOPE_COMPANY = "line__move__company_id"
    SCOPE_BRANCH = "line__move__branch_id"

    line = models.ForeignKey(StockMoveLine, on_delete=models.PROTECT, related_name="consumptions")
    layer = models.ForeignKey(StockLayer, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="consumption_quantity_positive")]
