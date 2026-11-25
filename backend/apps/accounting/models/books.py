"""Thin accounting (doc 16 step 4): chart of accounts, fiscal periods and an immutable double-entry journal.

Journal entries and lines are append-only (ORM guard here; database triggers in the migration, plus a deferred
trigger that refuses any entry whose lines do not balance). Money is NUMERIC(20,4) in the company's base currency.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models import ScopedModel
from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import TimeStamped

ASSET, LIABILITY, EQUITY, INCOME, EXPENSE = "asset", "liability", "equity", "income", "expense"
ACCOUNT_TYPES = [(ASSET, "Asset"), (LIABILITY, "Liability"), (EQUITY, "Equity"), (INCOME, "Income"), (EXPENSE, "Expense")]


class Account(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"  # branch staff can see (and post to) the company's chart

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=200)
    type = models.CharField(max_length=10, choices=ACCOUNT_TYPES)
    is_postable = models.BooleanField(default=True)  # groups (accounts with children) are not postable
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [models.UniqueConstraint(Lower("code"), "company", name="uniq_account_code_per_company")]

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class FiscalPeriod(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    OPEN, CLOSED = "open", "closed"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=40)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=6, choices=[(OPEN, "Open"), (CLOSED, "Closed")], default=OPEN)

    class Meta:
        ordering = ["start_date"]
        constraints = [
            models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date")), name="period_dates_ordered"),
            models.UniqueConstraint(fields=["company", "name"], name="uniq_period_name"),
            models.UniqueConstraint(fields=["company", "start_date"], name="uniq_period_start"),
        ]


class JournalEntry(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"  # head-office entries (no branch) are visible to company-wide roles only

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    entry_date = models.DateField()
    period = models.ForeignKey(FiscalPeriod, on_delete=models.PROTECT, related_name="+")
    source_type = models.CharField(max_length=40)
    source_id = models.CharField(max_length=64)
    posting_kind = models.CharField(max_length=20, default="main")
    request_hash = models.CharField(max_length=64)
    memo = models.CharField(max_length=500, blank=True)
    currency = models.CharField(max_length=3)
    total_debit = models.DecimalField(max_digits=20, decimal_places=4)
    total_credit = models.DecimalField(max_digits=20, decimal_places=4)
    reverses = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversal")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        verbose_name_plural = "journal entries"
        constraints = [
            models.UniqueConstraint(fields=["company", "source_type", "source_id", "posting_kind"], name="uniq_journal_per_source"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_journal_reference"),
            models.UniqueConstraint(fields=["company", "reference"], condition=models.Q(branch__isnull=True),
                                    name="uniq_journal_reference_head_office"),
            models.CheckConstraint(condition=models.Q(total_debit=models.F("total_credit")) & models.Q(total_debit__gt=0),
                                   name="journal_header_balanced"),
            models.CheckConstraint(condition=~models.Q(source_type="") & ~models.Q(source_id=""), name="journal_needs_source"),
        ]
        indexes = [models.Index(fields=["company", "entry_date"])]


class JournalLine(AppendOnlyModel):
    SCOPE_COMPANY = "entry__company_id"
    SCOPE_BRANCH = "entry__branch_id"

    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    debit = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    credit = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["entry_id", "line_no"]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(debit__gt=0, credit=0) | models.Q(credit__gt=0, debit=0)), name="journal_line_one_sided"),
            models.UniqueConstraint(fields=["entry", "line_no"], name="uniq_journal_line_no"),
        ]
        indexes = [models.Index(fields=["account"])]
