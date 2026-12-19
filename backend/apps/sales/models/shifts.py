"""A cashier's shift at one till: an opening float, then a counted drawer at close. A shift is open while ``closed_at`` is
empty. Closing is one-way; expected cash and variance are frozen when it closes."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class Shift(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey("sales.Terminal", on_delete=models.PROTECT, related_name="+")
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    client_shift_id = models.CharField(max_length=64)  # made on the till, so retries and offline replays are safe
    opened_at = models.DateTimeField()
    opening_float = models.DecimalField(max_digits=20, decimal_places=4)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    counted_cash = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    expected_cash = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    variance = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # counted - expected
    close_note = models.CharField(max_length=500, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # the second person, when a variance needed one
    variance_entry_id = models.BigIntegerField(null=True, blank=True)  # the journal entry that posted the difference

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["terminal", "client_shift_id"], name="uniq_shift_per_terminal_id"),
            models.UniqueConstraint(fields=["terminal"], condition=models.Q(closed_at__isnull=True), name="one_open_shift_per_terminal"),
            models.CheckConstraint(condition=models.Q(opening_float__gte=0), name="shift_float_not_negative"),
        ]
        indexes = [models.Index(fields=["company", "branch", "opened_at"])]


class CashMovement(ScopedModel, TimeStamped):
    """Cash put in or taken out of the drawer during a shift, with the reason. Counts toward expected cash; idempotent per shift."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    KINDS = [("in", "Cash in"), ("out", "Cash out")]

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="movements")
    client_move_id = models.CharField(max_length=64)
    kind = models.CharField(max_length=3, choices=KINDS)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    reason = models.CharField(max_length=255)
    moved_at = models.DateTimeField()
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["shift", "client_move_id"], name="uniq_cash_move_per_shift"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="cash_move_positive")]
