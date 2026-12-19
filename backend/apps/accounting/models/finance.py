"""Step 8 finance completion. Every rate, life, threshold and account mapping here is typed in by the company, never built in, and a
different person reviews it before it can be used. Money is NUMERIC(20,4) in the company's base currency."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models import ScopedModel
from apps.core.models.scoping import TimeStamped

U = settings.AUTH_USER_MODEL


class TaxRuleSet(ScopedModel, TimeStamped):
    """One version of a rate (VAT, withholding tax, income tax). Draft -> reviewed by someone other than its author. A reviewed rule is never
    edited: a change is a new version with a later effective date, so earlier periods keep the rate they used."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    KINDS = [("vat", "VAT"), ("wht", "Withholding tax"), ("income_tax", "Income tax"), ("other", "Other")]
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12, choices=KINDS)
    name = models.CharField(max_length=120)
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4)
    effective_from = models.DateField()
    source_note = models.CharField(max_length=500)  # where the rate came from (accountant, circular, date)
    account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # where the tax is booked
    status = models.CharField(max_length=10, default="draft")
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    reviewed_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "kind", "name", "effective_from"], name="uniq_taxrule_version"),
                       models.CheckConstraint(condition=models.Q(rate_percent__gte=0, rate_percent__lte=100), name="taxrule_rate_range"),
                       models.CheckConstraint(condition=models.Q(status__in=["draft", "reviewed"]), name="taxrule_status_known")]


class PettyCashFund(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=100)
    account = models.OneToOneField("accounting.Account", on_delete=models.PROTECT, related_name="+")  # its own asset account: the balance is read from it
    custodian = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    float_amount = models.DecimalField(max_digits=20, decimal_places=4)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="uniq_petty_fund_name"),
                       models.CheckConstraint(condition=models.Q(float_amount__gt=0), name="petty_float_positive")]


class PettyReplenishment(ScopedModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    fund = models.ForeignKey(PettyCashFund, on_delete=models.PROTECT, related_name="replenishments")
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    from_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    entry_date = models.DateField()
    journal_id = models.BigIntegerField()
    by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)


class Expense(ScopedModel, TimeStamped):
    """draft -> pending_approval -> approved -> posted (or rejected / cancelled). Paid from a bank or cash account, or from a petty cash fund."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    expense_date = models.DateField()
    payee = models.CharField(max_length=200)
    description = models.CharField(max_length=300, blank=True)
    account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")  # the expense account
    amount = models.DecimalField(max_digits=20, decimal_places=4)  # gross
    wht_rule = models.ForeignKey(TaxRuleSet, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    wht_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)  # the rate at the time, so a later rule never changes it
    wht_amount = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    pay_from = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    petty_fund = models.ForeignKey(PettyCashFund, null=True, blank=True, on_delete=models.PROTECT, related_name="expenses")
    receipt_ref = models.CharField(max_length=100, blank=True)
    no_receipt_reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, default="draft")
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    posted_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    journal_id = models.BigIntegerField(null=True, blank=True)
    note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="uniq_expense_ref"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="expense_amount_positive"),
                       models.CheckConstraint(condition=models.Q(status__in=["draft", "pending_approval", "approved", "posted", "rejected", "cancelled"]), name="expense_status_known")]


class FixedAsset(ScopedModel, TimeStamped):
    """draft -> active (reviewed by someone other than its author; only then does it depreciate) -> retired. Straight line, over a life the company types."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    cost = models.DecimalField(max_digits=20, decimal_places=4)
    salvage_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    life_months = models.PositiveIntegerField()
    in_service_date = models.DateField()
    asset_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    accumulated_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    expense_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    accumulated = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    status = models.CharField(max_length=10, default="draft")
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    reviewed_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    retired_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="uniq_asset_code"),
                       models.CheckConstraint(condition=models.Q(cost__gt=0, life_months__gt=0, salvage_value__gte=0, salvage_value__lte=models.F("cost")), name="asset_figures_sane"),
                       models.CheckConstraint(condition=models.Q(status__in=["draft", "active", "retired"]), name="asset_status_known")]


class DepreciationRun(ScopedModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    period = models.ForeignKey("accounting.FiscalPeriod", on_delete=models.PROTECT, related_name="+")
    total = models.DecimalField(max_digits=20, decimal_places=4)
    journal_id = models.BigIntegerField()
    by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "period"], name="uniq_depreciation_per_period")]


class DepreciationLine(models.Model):
    run = models.ForeignKey(DepreciationRun, on_delete=models.CASCADE, related_name="lines")
    asset = models.ForeignKey(FixedAsset, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=20, decimal_places=4)


class Budget(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=10, default="draft")  # draft -> approved (by someone other than the author)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="uniq_budget_name"),
                       models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date")), name="budget_dates_ordered"),
                       models.CheckConstraint(condition=models.Q(status__in=["draft", "approved"]), name="budget_status_known")]


class BudgetLine(models.Model):
    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="lines")
    account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    period = models.ForeignKey("accounting.FiscalPeriod", on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["budget", "account", "branch", "period"], name="uniq_budget_cell", nulls_distinct=False)]


class PeriodReopenRequest(ScopedModel, TimeStamped):
    """A closed period is reopened only against an approved request that gives a reason. One approval reopens it once."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    period = models.ForeignKey("accounting.FiscalPeriod", on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=500)
    status = models.CharField(max_length=10, default="pending")  # pending approved rejected used
    requested_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=["pending", "approved", "rejected", "used"]), name="reopen_status_known")]


class ChartReview(ScopedModel):
    """The record that the company's accountant reviewed the chart of accounts. Append only; the latest one counts. Blocks release until recorded."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    reviewer_name = models.CharField(max_length=200)
    reviewed_on = models.DateField()
    note = models.CharField(max_length=500, blank=True)
    recorded_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    recorded_at = models.DateTimeField(auto_now_add=True)
