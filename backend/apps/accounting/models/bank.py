"""Bank reconciliation. A statement is typed or imported from the bank, each statement line is matched one-to-one to a ledger line
of the bank account, and the statement is finished only when every line is matched and the books agree with the bank."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class BankStatement(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    OPEN, RECONCILED = "open", "reconciled"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=100)
    period_start = models.DateField()
    period_end = models.DateField()
    opening_balance = models.DecimalField(max_digits=20, decimal_places=4)
    closing_balance = models.DecimalField(max_digits=20, decimal_places=4)
    status = models.CharField(max_length=10, default="open")
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reconciled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reconciled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_bankstmt_client_key"),
                       models.CheckConstraint(condition=models.Q(period_end__gte=models.F("period_start")), name="bankstmt_dates_ordered"),
                       models.CheckConstraint(condition=models.Q(status__in=["open", "reconciled"]), name="bankstmt_status_known")]
        indexes = [models.Index(fields=["company", "account", "period_end"])]


class BankStatementLine(ScopedModel):
    SCOPE_COMPANY = "company_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    statement = models.ForeignKey(BankStatement, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    txn_date = models.DateField()
    description = models.CharField(max_length=300, blank=True)
    reference = models.CharField(max_length=100, blank=True)
    amount = models.DecimalField(max_digits=20, decimal_places=4)  # + money in, - money out, as the bank shows it

    class Meta:
        ordering = ["statement_id", "line_no"]
        constraints = [models.UniqueConstraint(fields=["statement", "line_no"], name="uniq_bankline_no"),
                       models.CheckConstraint(condition=~models.Q(amount=0), name="bankline_amount_nonzero")]


class BankMatch(ScopedModel, TimeStamped):
    """One statement line matched to one ledger line. Removed again if the match was wrong, until the statement is finished."""

    SCOPE_COMPANY = "company_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    line = models.OneToOneField(BankStatementLine, on_delete=models.CASCADE, related_name="match")
    journal_line = models.OneToOneField("accounting.JournalLine", on_delete=models.PROTECT, related_name="bank_match")
    matched_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
