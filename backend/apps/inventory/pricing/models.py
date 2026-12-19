"""Pricing data model (doc 15, stage 1B). A sub-package of Inventory: other modules go through ``pricing.lookup`` only."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models import WorkflowDocument
from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import ScopedModel
from apps.core.models.tenancy import TimeStamped

FIXED, MARKUP, MARGIN = "fixed", "markup", "margin"
METHODS = [(FIXED, "Fixed price"), (MARKUP, "Cost plus markup %"), (MARGIN, "Target margin %")]
COSTING = [("fifo", "FIFO"), ("average", "Weighted average"), ("standard", "Standard cost")]


class PriceLevel(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [models.UniqueConstraint("company", Lower("code"), name="uniq_pricelevel_code_per_company")]


class PriceList(WorkflowDocument):
    """A named set of prices for one level. Editable while draft; goes live only after approval and publishing."""

    WORKFLOW_TYPE = "price_list"
    SCOPE_VISIBILITY = "any"  # branch staff must see company-wide lists

    name = models.CharField(max_length=120)
    level = models.ForeignKey(PriceLevel, on_delete=models.PROTECT, related_name="+")
    currency = models.CharField(max_length=3)
    priority = models.IntegerField(default=0)  # higher wins when lists overlap
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)  # switched off by withdrawing the list or publishing its revision
    supersedes = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="revision")
    default_method = models.CharField(max_length=10, choices=METHODS[1:], blank=True)  # for variants with no item
    default_value = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(end_date__isnull=True) | models.Q(end_date__gte=models.F("start_date")),
                                   name="pricelist_dates_ordered"),
            models.CheckConstraint(
                condition=(models.Q(default_method="", default_value__isnull=True)
                           | (~models.Q(default_method="") & models.Q(default_value__isnull=False))),
                name="pricelist_default_rule_complete"),
        ]
        indexes = [models.Index(fields=["company", "status", "is_active"])]


class PriceListItem(ScopedModel):
    SCOPE_COMPANY = "price_list__company_id"
    SCOPE_BRANCH = "price_list__branch_id"
    SCOPE_VISIBILITY = "any"

    price_list = models.ForeignKey(PriceList, on_delete=models.PROTECT, related_name="items")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    min_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=1)  # quantity-break tier (in packs when packaging is set)
    packaging_id = models.BigIntegerField(null=True, blank=True)  # catalog.Packaging; null = the base unit (plain id: no cross-module FK)
    method = models.CharField(max_length=10, choices=METHODS)
    value = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["price_list", "variant", "min_quantity"], condition=models.Q(packaging_id__isnull=True),
                                    name="uniq_pricelist_item_tier"),
            models.UniqueConstraint(fields=["price_list", "variant", "packaging_id", "min_quantity"],
                                    condition=models.Q(packaging_id__isnull=False), name="uniq_pricelist_item_pack_tier"),
            models.CheckConstraint(condition=models.Q(min_quantity__gt=0), name="priceitem_min_quantity_positive"),
            models.CheckConstraint(condition=models.Q(value__gte=0), name="priceitem_value_not_negative"),
        ]


class PriceHistory(AppendOnlyModel):
    """What each list said when it was published. Append-only; a later change is a new list version."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    price_list = models.ForeignKey(PriceList, on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    min_quantity = models.DecimalField(max_digits=20, decimal_places=4)
    packaging_id = models.BigIntegerField(null=True, blank=True)
    method = models.CharField(max_length=10)
    value = models.DecimalField(max_digits=20, decimal_places=4)
    price = models.DecimalField(max_digits=20, decimal_places=4, null=True)  # the price it produced, if computable then
    cost = models.DecimalField(max_digits=20, decimal_places=4, null=True)
    below_cost = models.BooleanField(default=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["company", "variant", "recorded_at"])]


class PricingSettings(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    costing_method = models.CharField(max_length=10, choices=COSTING, default="fifo")
    rounding_step = models.DecimalField(max_digits=10, decimal_places=4, default=1)  # derived prices round to this

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(rounding_step__gt=0), name="pricing_rounding_positive")]


class StandardCost(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    cost = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "variant"], name="uniq_standardcost_variant")]
