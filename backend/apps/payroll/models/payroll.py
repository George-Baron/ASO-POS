"""HR and payroll. No rate, band, relief or limit is built in: every number comes from a rule set the company enters and has reviewed."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models.scoping import ScopedModel, TimeStamped

CALCS = [("fixed", "Fixed amount"), ("percent_of_basic", "Percent of basic"), ("percent_of_pensionable", "Percent of pensionable earnings"), ("percent_of_gross", "Percent of gross")]
KINDS = [("earning", "Earning"), ("deduction", "Deduction from the employee"), ("employer", "Employer cost")]


class PayrollAccounts(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    net_pay_payable = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")  # what we owe staff until paid
    tax_payable = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")  # income tax withheld from staff, owed to the tax authority


class PayrollRuleSet(ScopedModel, TimeStamped):
    """A dated set of payroll rules. Editable only while draft; a reviewed set is never changed (copy it instead)."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, default="draft")  # draft | reviewed
    basic_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")  # salary expense for basic pay
    basic_taxable = models.BooleanField(default=True)
    basic_pensionable = models.BooleanField(default=True)
    annual_fixed_relief = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # taken off yearly taxable pay
    annual_relief_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)  # percent of yearly gross taken off taxable pay
    source_note = models.CharField(max_length=500, blank=True)  # where these rules came from
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(Lower("name"), "company", name="uniq_rule_set_name")]


class PayComponent(ScopedModel):
    SCOPE_COMPANY = "rule_set__company_id"
    SCOPE_VISIBILITY = "any"

    rule_set = models.ForeignKey(PayrollRuleSet, on_delete=models.CASCADE, related_name="components")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=10, choices=KINDS)
    calc = models.CharField(max_length=24, choices=CALCS)
    rate = models.DecimalField(max_digits=9, decimal_places=4, default=0)  # percent, for the percent calcs
    amount = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # default monthly amount, for fixed
    taxable = models.BooleanField(default=False)  # earnings: counts toward taxable pay
    pensionable = models.BooleanField(default=False)  # earnings: counts toward the pensionable base
    reduces_taxable = models.BooleanField(default=False)  # deductions: taken off taxable pay before tax
    expense_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # earnings and employer costs
    liability_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # deductions and employer costs

    class Meta:
        ordering = ["rule_set_id", "id"]
        constraints = [models.UniqueConstraint(fields=["rule_set", "code"], name="uniq_pay_component_code")]


class TaxBand(ScopedModel):
    SCOPE_COMPANY = "rule_set__company_id"
    SCOPE_VISIBILITY = "any"

    rule_set = models.ForeignKey(PayrollRuleSet, on_delete=models.CASCADE, related_name="bands")
    lower = models.DecimalField(max_digits=20, decimal_places=4)  # yearly taxable pay where the band starts
    upper = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # null: no upper limit
    rate = models.DecimalField(max_digits=9, decimal_places=4)  # percent

    class Meta:
        ordering = ["rule_set_id", "lower"]
        constraints = [models.UniqueConstraint(fields=["rule_set", "lower"], name="uniq_tax_band_lower")]


class Employee(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    full_name = models.CharField(max_length=200)
    department = models.CharField(max_length=100, blank=True)
    job_title = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    monthly_basic = models.DecimalField(max_digits=20, decimal_places=4)
    bank_name = models.CharField(max_length=100, blank=True)
    bank_account = models.CharField(max_length=40, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("code"), "company", name="uniq_employee_code"),
                       models.CheckConstraint(condition=models.Q(monthly_basic__gte=0), name="employee_basic_not_negative")]


class EmployeeComponentAmount(ScopedModel):
    """An employee's own monthly amount for a fixed component (instead of the rule set's default)."""

    SCOPE_COMPANY = "employee__company_id"
    SCOPE_BRANCH = "employee__branch_id"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="component_amounts")
    code = models.CharField(max_length=20)  # matches PayComponent.code in any rule set
    amount = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["employee", "code"], name="uniq_employee_component")]


class PayRun(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    period_start = models.DateField()
    period_end = models.DateField()
    rule_set = models.ForeignKey(PayrollRuleSet, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=12, default="draft")  # draft | calculated | approved | posted | paid | reversed | cancelled
    client_key = models.CharField(max_length=64)
    total_gross = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total_deductions = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total_tax = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total_net = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total_employer = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    posted_on = models.DateField(null=True, blank=True)
    paid_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=500, blank=True)  # why it was reversed or cancelled

    class Meta:
        ordering = ["-period_start", "-id"]
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_pay_run_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_pay_run_reference"),
                       models.CheckConstraint(condition=models.Q(period_end__gte=models.F("period_start")), name="pay_run_period_order")]


class Payslip(ScopedModel):
    SCOPE_COMPANY = "run__company_id"
    SCOPE_BRANCH = "run__branch_id"

    run = models.ForeignKey(PayRun, on_delete=models.CASCADE, related_name="payslips")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    basic = models.DecimalField(max_digits=20, decimal_places=4)
    gross = models.DecimalField(max_digits=20, decimal_places=4)
    deductions = models.DecimalField(max_digits=20, decimal_places=4)
    tax = models.DecimalField(max_digits=20, decimal_places=4)
    net = models.DecimalField(max_digits=20, decimal_places=4)
    employer_cost = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        ordering = ["run_id", "employee_id"]
        constraints = [models.UniqueConstraint(fields=["run", "employee"], name="uniq_payslip_employee")]


class PayslipLine(ScopedModel):
    SCOPE_COMPANY = "payslip__run__company_id"
    SCOPE_BRANCH = "payslip__run__branch_id"

    payslip = models.ForeignKey(Payslip, on_delete=models.CASCADE, related_name="lines")
    kind = models.CharField(max_length=10)  # earning | deduction | tax | employer
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    expense_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    liability_account = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["payslip_id", "id"]
