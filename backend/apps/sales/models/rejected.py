"""A sale a till sent that the server refused. The till keeps its own copy and shows it as needing attention; this is the
office's copy, so a manager can see what was refused and why without walking to the till. It is a review record, never a
sale: nothing was posted. It closes when the same sale is later accepted, or when a manager dismisses it with a reason."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class RejectedSale(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    OPEN, RESOLVED, DISMISSED = "open", "resolved", "dismissed"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey("sales.Terminal", on_delete=models.PROTECT, related_name="+")
    client_txn_id = models.CharField(max_length=64)
    cashier_id_sent = models.BigIntegerField()  # as the till named them; may not be a valid user, which is part of why it was refused
    sold_at = models.DateTimeField()
    paid_total = models.DecimalField(max_digits=20, decimal_places=4)  # what the till says the customer handed over
    payload = models.JSONField()  # lines and payments exactly as sent
    code = models.CharField(max_length=60)
    detail = models.CharField(max_length=500)
    attempts = models.PositiveIntegerField(default=1)
    first_rejected_at = models.DateTimeField()
    last_rejected_at = models.DateTimeField()
    status = models.CharField(max_length=10, default=OPEN)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    resolution_note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["terminal", "client_txn_id"], name="uniq_rejected_per_terminal_txn")]
        indexes = [models.Index(fields=["company", "branch", "status"])]
