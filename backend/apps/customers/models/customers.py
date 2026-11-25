"""Customers and loyalty (doc 16 step 7). Customers belong to the company, not a branch: every branch can see them
(``SCOPE_VISIBILITY = "any"``), gated by the customer permissions. Structures only; earning rules come later."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import ScopedModel
from apps.core.models.tenancy import TimeStamped

ENTRY_KINDS = [("earn", "Earned"), ("redeem", "Redeemed"), ("adjust", "Manual adjustment"), ("expire", "Expired"),
               ("reversal", "Reversal")]


class Customer(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40, blank=True)  # as entered
    phone_normalised = models.CharField(max_length=20, null=True, blank=True)  # +<country><number>; the identity
    email = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "phone_normalised"], name="uniq_customer_phone_per_company",
                                    condition=models.Q(phone_normalised__isnull=False)),
        ]
        indexes = [models.Index(fields=["company", "name"])]

    def __str__(self) -> str:
        return self.name


class LoyaltyAccount(ScopedModel, TimeStamped):
    """Exactly one per customer. ``balance`` is a projection of the entries, changed only by the loyalty service."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    customer = models.OneToOneField(Customer, on_delete=models.PROTECT, related_name="loyalty_account")
    balance = models.BigIntegerField(default=0)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(balance__gte=0), name="loyalty_balance_not_negative")]


class LoyaltyEntry(AppendOnlyModel):
    """The points ledger. Append-only; corrected by a reversal entry. ``(company, source_type, source_id)`` is unique,
    so the same sale or action can never award or redeem points twice."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    account = models.ForeignKey(LoyaltyAccount, on_delete=models.PROTECT, related_name="entries")
    kind = models.CharField(max_length=10, choices=ENTRY_KINDS)
    points = models.BigIntegerField()  # signed
    balance_after = models.BigIntegerField()
    source_type = models.CharField(max_length=40)
    source_id = models.CharField(max_length=64)
    memo = models.CharField(max_length=255, blank=True)
    reverses = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversal")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "source_type", "source_id"], name="uniq_loyalty_source_key"),
            models.CheckConstraint(condition=~models.Q(points=0), name="loyalty_points_nonzero"),
            models.CheckConstraint(condition=models.Q(balance_after__gte=0), name="loyalty_balance_after_not_negative"),
        ]
        indexes = [models.Index(fields=["account", "id"])]


class LoyaltySettings(ScopedModel, TimeStamped):
    """The company's earning rule: ``earn_points`` points for every whole ``per_amount`` spent. No row, or 0 points,
    means nothing is earned. The numbers are the company's to choose; none is assumed."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    earn_points = models.PositiveIntegerField(default=0)
    per_amount = models.DecimalField(max_digits=20, decimal_places=4, default=0)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(earn_points=0) | models.Q(per_amount__gt=0), name="loyalty_rule_needs_amount")]
