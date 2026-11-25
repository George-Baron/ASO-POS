"""A cashier's till PIN. Only a hash is stored. Five wrong tries lock the PIN for a while."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class CashierPin(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    pin_hash = models.CharField(max_length=255)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    set_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "user"], name="uniq_cashier_pin_per_company")]
