"""Step 7: customer credit, commission, CRM and delivery zones. Every rate, limit and fee here is typed in by the company; none has a built-in value."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel
from apps.core.models.tenancy import TimeStamped


class CreditTerms(ScopedModel, TimeStamped):
    """A customer who buys on credit. No row = a cash customer (no credit check). A row with a zero limit allows no credit at all."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    customer_id = models.BigIntegerField()  # loose link: sales never imports customers
    credit_limit = models.DecimalField(max_digits=20, decimal_places=4)
    terms_days = models.PositiveIntegerField()
    on_hold = models.BooleanField(default=False)
    hold_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "customer_id"], name="uniq_credit_terms_customer"),
                       models.CheckConstraint(condition=models.Q(credit_limit__gte=0), name="credit_limit_not_negative")]


class DeliveryZone(ScopedModel, TimeStamped):
    """Where the shop delivers and what it charges. Typed by the company; the shop offers no delivery until a zone exists."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=100)
    areas = models.CharField(max_length=500, blank=True)  # free text the customer reads: "Ikeja, Maryland, Yaba"
    fee = models.DecimalField(max_digits=20, decimal_places=4)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="uniq_delivery_zone_name"),
                       models.CheckConstraint(condition=models.Q(fee__gte=0), name="delivery_fee_not_negative")]


class SalesRep(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4)  # typed by the company
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "user"], name="uniq_sales_rep"),
                       models.CheckConstraint(condition=models.Q(rate_percent__gte=0, rate_percent__lte=100), name="rep_rate_range")]


class CommissionAccounts(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "full"
    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    expense = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    payable = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")


class CommissionRun(ScopedModel, TimeStamped):
    """draft -> pending_approval -> approved -> posted (or rejected / cancelled). Posting books the expense and the payable. Paying it is
    done elsewhere, by a person; this run never pays anyone."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    period_start = models.DateField()
    period_end = models.DateField()
    status = models.CharField(max_length=20, default="draft")
    total = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    posted_on = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="uniq_commission_run_ref"),
                       models.CheckConstraint(condition=models.Q(period_end__gte=models.F("period_start")), name="commission_period_ordered"),
                       models.CheckConstraint(condition=models.Q(status__in=["draft", "pending_approval", "approved", "posted", "rejected", "cancelled"]), name="commission_status_known")]


class CommissionLine(models.Model):
    run = models.ForeignKey(CommissionRun, on_delete=models.CASCADE, related_name="lines")
    rep = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    sales_base = models.DecimalField(max_digits=20, decimal_places=4)  # posted sales before tax
    returns_base = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # returns before tax, taken off
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4)
    amount = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "rep"], name="uniq_commission_line_rep")]


class Lead(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40, blank=True)
    phone_digits = models.CharField(max_length=20, blank=True, db_index=True)  # digits only, for duplicate checks
    email = models.CharField(max_length=254, blank=True)
    source = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=12, default="new")  # new, contacted, qualified, lost, converted
    lost_reason = models.CharField(max_length=300, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    customer_id = models.BigIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=["new", "contacted", "qualified", "lost", "converted"]), name="lead_status_known")]


class Opportunity(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=200)
    customer_id = models.BigIntegerField()
    lead = models.ForeignKey(Lead, null=True, blank=True, on_delete=models.PROTECT, related_name="opportunities")
    expected_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    status = models.CharField(max_length=8, default="open")  # open, won, lost
    lost_reason = models.CharField(max_length=300, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quotation = models.OneToOneField("sales.Quotation", null=True, blank=True, on_delete=models.PROTECT, related_name="opportunity")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=["open", "won", "lost"]), name="opportunity_status_known")]
