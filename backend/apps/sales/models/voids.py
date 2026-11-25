"""A void: the whole of one sale taken back while its shift is still open, authorised by a manager at the till (PIN) who holds
``sales.sale.void``. It is its own record, not a workflow document: the manager's authorisation is the approval. It reverses the
stock and the ledger exactly as the sale posted them and never edits the sale."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class SaleVoid(ScopedModel, TimeStamped):
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    sale = models.OneToOneField("sales.Sale", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    reason = models.CharField(max_length=500)
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")  # who asked, at the till
    authorised_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")  # the manager whose PIN was used
    voided_at = models.DateTimeField()
    total = models.DecimalField(max_digits=20, decimal_places=4)
    cash_amount = models.DecimalField(max_digits=20, decimal_places=4)
    bank_amount = models.DecimalField(max_digits=20, decimal_places=4)
    cost_total = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "client_key"], name="uniq_void_client_key"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_void_reference"),
        ]
