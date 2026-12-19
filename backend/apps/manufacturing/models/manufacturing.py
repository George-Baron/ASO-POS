"""Manufacturing: bills of materials, production orders, material issue, work in progress, quality checks, finished goods."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import ScopedModel, TimeStamped

STATUSES = [("draft", "Draft"), ("released", "Released"), ("in_progress", "In progress"), ("completed", "Completed"), ("cancelled", "Cancelled")]


class ManufacturingAccounts(ScopedModel, TimeStamped):
    """Debit finished goods inventory, credit work in progress (materials) and the conversion account (labour and overhead added)."""

    SCOPE_COMPANY = "company_id"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    inventory = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    wip = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    conversion = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")


class Bom(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=200)
    output_variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    output_quantity = models.DecimalField(max_digits=20, decimal_places=4)  # what one run of the recipe makes
    requires_quality_check = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)  # a revision is a new row; an order keeps the version it was made from
    supersedes = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(Lower("code"), "company", "version", name="uniq_bom_code_version"),
                       models.CheckConstraint(condition=models.Q(output_quantity__gt=0), name="bom_output_positive")]


class BomComponent(ScopedModel):
    SCOPE_COMPANY = "bom__company_id"
    SCOPE_VISIBILITY = "any"

    bom = models.ForeignKey(Bom, on_delete=models.CASCADE, related_name="components")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)  # per run
    scrap_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)  # extra allowed for waste

    class Meta:
        ordering = ["bom_id", "id"]
        constraints = [models.UniqueConstraint(fields=["bom", "variant"], name="uniq_bom_component"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0), name="bom_component_positive"),
                       models.CheckConstraint(condition=models.Q(scrap_percent__gte=0, scrap_percent__lt=100), name="bom_scrap_range")]


class ProductionOrder(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    bom = models.ForeignKey(Bom, on_delete=models.PROTECT, related_name="+")
    output_variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    planned_quantity = models.DecimalField(max_digits=20, decimal_places=4)
    status = models.CharField(max_length=12, choices=STATUSES, default="draft")
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    source_location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")  # materials come from here
    output_location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")  # finished goods go here
    memo = models.CharField(max_length=500, blank=True)
    materials_cost = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # issued so far, net of reversals
    conversion_cost = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # labour and overhead, set at completion
    good_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    rejected_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    cancel_reason = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_production_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_production_reference"),
                       models.CheckConstraint(condition=models.Q(planned_quantity__gt=0), name="production_planned_positive")]


class ProductionOrderComponent(ScopedModel):
    SCOPE_COMPANY = "order__company_id"
    SCOPE_BRANCH = "order__branch_id"

    order = models.ForeignKey(ProductionOrder, on_delete=models.CASCADE, related_name="components")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    planned_quantity = models.DecimalField(max_digits=20, decimal_places=4)  # copied from the recipe when the order was made
    issued_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=0)

    class Meta:
        ordering = ["order_id", "id"]
        constraints = [models.UniqueConstraint(fields=["order", "variant"], name="uniq_order_component")]


class ProductionIssue(AppendOnlyModel):
    """Materials taken from stock into work in progress. Reversed, never edited."""

    SCOPE_COMPANY = "order__company_id"
    SCOPE_BRANCH = "order__branch_id"

    order = models.ForeignKey(ProductionOrder, on_delete=models.PROTECT, related_name="issues")
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    move = models.ForeignKey("inventory.StockMove", on_delete=models.PROTECT, related_name="+")
    cost = models.DecimalField(max_digits=20, decimal_places=4)
    lines = models.JSONField(default=list)  # [{variant, quantity, cost}]
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["order", "client_key"], name="uniq_production_issue_key")]


class ProductionReceipt(AppendOnlyModel):
    """Finished goods received at the cost of everything put into them. Reversed, never edited."""

    SCOPE_COMPANY = "order__company_id"
    SCOPE_BRANCH = "order__branch_id"

    order = models.ForeignKey(ProductionOrder, on_delete=models.PROTECT, related_name="receipts")
    move = models.ForeignKey("inventory.StockMove", on_delete=models.PROTECT, related_name="+")
    good_quantity = models.DecimalField(max_digits=20, decimal_places=4)
    rejected_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    materials_cost = models.DecimalField(max_digits=20, decimal_places=4)
    conversion_cost = models.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = models.DecimalField(max_digits=20, decimal_places=4)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class QualityCheck(AppendOnlyModel):
    SCOPE_COMPANY = "order__company_id"
    SCOPE_BRANCH = "order__branch_id"

    order = models.ForeignKey(ProductionOrder, on_delete=models.PROTECT, related_name="checks")
    checked_quantity = models.DecimalField(max_digits=20, decimal_places=4)
    rejected_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    passed = models.BooleanField()
    notes = models.CharField(max_length=500, blank=True)
    checked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order_id", "id"]
        constraints = [models.CheckConstraint(condition=models.Q(checked_quantity__gt=0, rejected_quantity__gte=0), name="quality_quantities")]


class ProductionIssueReversal(AppendOnlyModel):
    SCOPE_COMPANY = "issue__order__company_id"
    SCOPE_BRANCH = "issue__order__branch_id"

    issue = models.OneToOneField(ProductionIssue, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class ProductionReceiptReversal(AppendOnlyModel):
    SCOPE_COMPANY = "receipt__order__company_id"
    SCOPE_BRANCH = "receipt__order__branch_id"

    receipt = models.OneToOneField(ProductionReceipt, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class WorkCentre(ScopedModel, TimeStamped):
    """A place or machine where work is done. The hourly cost rate is typed by the company."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    hourly_rate = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    hours_per_day = models.DecimalField(max_digits=5, decimal_places=2, default=8)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("code"), "company", name="uniq_work_centre_code"),
                       models.CheckConstraint(condition=models.Q(hourly_rate__gte=0, hours_per_day__gt=0), name="work_centre_figures_sane")]


class RouteStep(ScopedModel):
    """One step of how a recipe is made, in order."""
    SCOPE_COMPANY = "bom__company_id"
    SCOPE_VISIBILITY = "any"
    bom = models.ForeignKey(Bom, on_delete=models.CASCADE, related_name="route_steps")
    sequence = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    work_centre = models.ForeignKey(WorkCentre, on_delete=models.PROTECT, related_name="+")
    setup_minutes = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    run_minutes_per_unit = models.DecimalField(max_digits=10, decimal_places=4, default=0)

    class Meta:
        ordering = ["bom_id", "sequence"]
        constraints = [models.UniqueConstraint(fields=["bom", "sequence"], name="uniq_route_sequence"),
                       models.CheckConstraint(condition=models.Q(setup_minutes__gte=0, run_minutes_per_unit__gte=0), name="route_minutes_not_negative")]
