"""Fulfilment: a pick list takes the goods of one order from the bins, packs them and sends them out."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel

ACTIVE = ["open", "picked", "packed"]


class PickList(ScopedModel):
    """A task document. It moves no stock and posts nothing: the sale already did (web orders) or will (customer orders)."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    order = models.ForeignKey("sales.SalesOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="pick_lists")
    web_order = models.ForeignKey("sales.WebOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="pick_lists")
    status = models.CharField(max_length=10, default="open")  # open -> picked -> packed -> dispatched -> delivered (or cancelled)
    packages = models.PositiveIntegerField(null=True, blank=True)
    pack_note = models.CharField(max_length=300, blank=True)
    carrier = models.CharField(max_length=100, blank=True)
    waybill = models.CharField(max_length=100, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    delivered_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    delivered_to = models.CharField(max_length=200, blank=True)  # who signed for it
    delivery_note = models.CharField(max_length=500, blank=True)
    closing_note = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "client_key"], name="uniq_pick_key"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_pick_reference"),
            models.CheckConstraint(condition=models.Q(status__in=["open", "picked", "packed", "dispatched", "delivered", "cancelled"]), name="pick_status_known"),
            models.CheckConstraint(condition=(models.Q(order__isnull=False, web_order__isnull=True) | models.Q(order__isnull=True, web_order__isnull=False)),
                                   name="pick_for_exactly_one_order"),
            # one list in progress per order, so two pickers never take the same goods
            models.UniqueConstraint(fields=["order"], condition=models.Q(status__in=ACTIVE), name="one_active_pick_per_order"),
            models.UniqueConstraint(fields=["web_order"], condition=models.Q(status__in=ACTIVE), name="one_active_pick_per_web_order"),
        ]


class PickListLine(ScopedModel):
    SCOPE_COMPANY = "pick_list__company_id"
    SCOPE_BRANCH = "pick_list__branch_id"

    pick_list = models.ForeignKey(PickList, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    sku = models.CharField(max_length=60)
    name = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=20, decimal_places=4)  # to pick
    picked = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    short_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["pick_list_id", "line_no"]
        constraints = [
            models.UniqueConstraint(fields=["pick_list", "line_no"], name="uniq_pick_line_no"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="pick_line_qty_positive"),
            models.CheckConstraint(condition=models.Q(picked__isnull=True) | (models.Q(picked__gte=0) & models.Q(picked__lte=models.F("quantity"))), name="pick_line_picked_in_range"),
        ]
