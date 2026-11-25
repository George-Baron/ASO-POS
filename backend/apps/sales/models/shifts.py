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

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["terminal", "client_shift_id"], name="uniq_shift_per_terminal_id"),
            models.UniqueConstraint(fields=["terminal"], condition=models.Q(closed_at__isnull=True), name="one_open_shift_per_terminal"),
            models.CheckConstraint(condition=models.Q(opening_float__gte=0), name="shift_float_not_negative"),
        ]
        indexes = [models.Index(fields=["company", "branch", "opened_at"])]
