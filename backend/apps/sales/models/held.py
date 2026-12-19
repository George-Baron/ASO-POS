"""Held sales, line voids before payment, and receipt reprints: till events the office keeps a record of.
A held sale reserves no stock. None of these touch the ledger."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class HeldSale(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    STATUSES = [("held", "Held"), ("recalled", "Recalled"), ("discarded", "Discarded")]

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey("sales.Terminal", on_delete=models.PROTECT, related_name="+")
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    client_hold_id = models.CharField(max_length=64)  # made on the till: a replay finds the same hold
    held_at = models.DateTimeField()
    customer_id = models.BigIntegerField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)
    lines = models.JSONField()  # what was in the cart, with the prices the till showed
    status = models.CharField(max_length=10, choices=STATUSES, default="held")
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["terminal", "client_hold_id"], name="uniq_hold_per_terminal_id")]


class LineVoid(ScopedModel, TimeStamped):
    """A line taken off the cart before payment, with the reason. After payment only a return or a void of the sale is allowed."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey("sales.Terminal", on_delete=models.PROTECT, related_name="+")
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    client_event_id = models.CharField(max_length=64)
    variant_id = models.BigIntegerField()
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_price = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    reason = models.CharField(max_length=255)
    voided_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["terminal", "client_event_id"], name="uniq_line_void_per_terminal_id")]


class ReceiptReprint(ScopedModel, TimeStamped):
    """Every reprint of a receipt is logged as a copy: who, when, which sale."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey("sales.Terminal", on_delete=models.PROTECT, related_name="+")
    sale = models.ForeignKey("sales.Sale", on_delete=models.PROTECT, related_name="reprints")
    client_event_id = models.CharField(max_length=64)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    printed_at = models.DateTimeField()
    copy_no = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["terminal", "client_event_id"], name="uniq_reprint_per_terminal_id")]
