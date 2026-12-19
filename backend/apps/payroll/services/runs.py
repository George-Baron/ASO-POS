"""Pay runs: prepare, calculate, approve (a different person), post to the ledger, pay, reverse.

The calculation order is fixed: earnings, then employee deductions, then income tax on (taxable earnings less the deductions that
reduce taxable pay, less the reliefs) using the rule set's yearly bands, then net pay. Every number comes from the run's rule set,
which must be reviewed before the run is approved. A posted run is never edited; it is reversed.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.accounting.models import JournalEntry
from apps.accounting.services.posting import JLine, post_entry, reverse_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.payroll.models import (
    Employee,
    EmployeeComponentAmount,
    PayComponent,
    PayrollAccounts,
    PayrollRuleSet,
    PayRun,
    Payslip,
    PayslipLine,
    TaxBand,
)
from apps.payroll.services.common import HUNDRED, ZERO, account, q4

PREPARE, APPROVE, POST, PAY, REVERSE = "payroll.run.prepare", "payroll.run.approve", "payroll.run.post", "payroll.run.pay", "payroll.run.reverse"
LIVE = ("draft", "calculated", "approved", "posted", "paid")
TWELVE = Decimal(12)


def _lock(run: PayRun) -> PayRun:
    return PayRun.objects.unscoped().select_for_update().get(pk=run.pk)


def create_run(*, actor, company: Company, branch: Branch, period_start: date, period_end: date, rule_set: PayrollRuleSet, client_key: str) -> tuple[PayRun, bool]:
    rbac.require_perm(actor, PREPARE, company.pk, branch.pk)
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if period_end < period_start:
        raise ValidationFailure("The period ends before it starts.", code="bad_dates")
    if rule_set.company_id != company.pk:
        raise ValidationFailure("Unknown rule set.", code="unknown_rule_set")
    if period_start < rule_set.valid_from or (rule_set.valid_to is not None and period_end > rule_set.valid_to):
        raise ValidationFailure("This rule set does not cover the whole period.", code="rule_set_dates")
    if (ex := PayRun.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        if (ex.branch_id, ex.period_start, ex.period_end, ex.rule_set_id) != (branch.pk, period_start, period_end, rule_set.pk):
            raise Conflict("That client key was already used for a different pay run.", code="key_reused")
        return ex, False
    try:
        with transaction.atomic():
            Branch.objects.unscoped().select_for_update().get(pk=branch.pk)  # one new run at a time per branch
            if PayRun.objects.unscoped().filter(company=company, branch=branch, status__in=LIVE, period_start__lte=period_end, period_end__gte=period_start).exists():
                raise Conflict("This branch already has a pay run covering some of these dates.", code="period_overlap")
            run = PayRun.objects.unscoped().create(company=company, branch=branch, period_start=period_start, period_end=period_end, rule_set=rule_set, client_key=key,
                                                    created_by=actor, reference=numbering.allocate(company=company, doc_type="pay_run", branch=branch))
            audit.record(action="payroll.run.created", actor=actor, obj=run, after={"reference": run.reference})
    except IntegrityError:
        if (ex := PayRun.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
            return ex, False
        raise
    return run, True


def _tax(rs: PayrollRuleSet, bands: list[TaxBand], taxable_month: Decimal, gross_month: Decimal) -> Decimal:
    annual = taxable_month * TWELVE - rs.annual_fixed_relief - rs.annual_relief_percent / HUNDRED * gross_month * TWELVE
    if annual <= 0 or not bands:
        return ZERO
    total = ZERO
    for b in bands:
        top = annual if b.upper is None else min(annual, b.upper)
        if top > b.lower:
            total += (top - b.lower) * b.rate / HUNDRED
    return q4(total / TWELVE)


def _slip(run: PayRun, rs: PayrollRuleSet, comps: list[PayComponent], bands: list[TaxBand], e: Employee, overrides: dict[str, Decimal]):
    basic = e.monthly_basic
    lines = [dict(kind="earning", code="BASIC", name="Basic pay", amount=basic, expense_account_id=rs.basic_account_id, liability_account_id=None)]
    gross, taxable, pensionable = basic, basic if rs.basic_taxable else ZERO, basic if rs.basic_pensionable else ZERO
    for c in (c for c in comps if c.kind == "earning"):
        amt = overrides.get(c.code, c.amount) if c.calc == "fixed" else q4(basic * c.rate / HUNDRED)
        if amt <= 0:
            continue
        lines.append(dict(kind="earning", code=c.code, name=c.name, amount=amt, expense_account_id=c.expense_account_id, liability_account_id=None))
        gross += amt
        taxable += amt if c.taxable else ZERO
        pensionable += amt if c.pensionable else ZERO

    def work(c: PayComponent) -> Decimal:
        if c.calc == "fixed":
            return overrides.get(c.code, c.amount)
        base = {"percent_of_basic": basic, "percent_of_pensionable": pensionable, "percent_of_gross": gross}[c.calc]
        return q4(base * c.rate / HUNDRED)

    deductions = ZERO
    reducing = ZERO
    for c in (c for c in comps if c.kind == "deduction"):
        amt = work(c)
        if amt <= 0:
            continue
        lines.append(dict(kind="deduction", code=c.code, name=c.name, amount=amt, expense_account_id=None, liability_account_id=c.liability_account_id))
        deductions += amt
        reducing += amt if c.reduces_taxable else ZERO
    tax = _tax(rs, bands, max(ZERO, taxable - reducing), gross)
    if tax > 0:
        lines.append(dict(kind="tax", code="TAX", name="Income tax", amount=tax, expense_account_id=None, liability_account_id=None))
    employer = ZERO
    for c in (c for c in comps if c.kind == "employer"):
        amt = work(c)
        if amt <= 0:
            continue
        lines.append(dict(kind="employer", code=c.code, name=c.name, amount=amt, expense_account_id=c.expense_account_id, liability_account_id=c.liability_account_id))
        employer += amt
    net = gross - deductions - tax
    if net < 0:
        raise ValidationFailure(f"{e.code}: deductions and tax are more than pay. Check the rules or the employee's amounts.", code="net_negative")
    return dict(basic=basic, gross=gross, deductions=deductions, tax=tax, net=net, employer_cost=employer), lines


def calculate_run(*, actor, run: PayRun) -> PayRun:
    rbac.require_perm(actor, PREPARE, run.company_id, run.branch_id)
    with transaction.atomic():
        run = _lock(run)
        if run.status not in ("draft", "calculated"):
            raise Conflict("Only a draft or calculated run can be calculated again.", code="not_open")
        rs = run.rule_set
        comps = list(PayComponent.objects.unscoped().filter(rule_set=rs).order_by("pk"))
        bands = list(TaxBand.objects.unscoped().filter(rule_set=rs).order_by("lower"))
        staff = list(Employee.objects.unscoped().filter(company_id=run.company_id, branch_id=run.branch_id, is_active=True, start_date__lte=run.period_end)
                     .filter(Q(end_date__isnull=True) | Q(end_date__gte=run.period_start)).order_by("code"))
        if not staff:
            raise ValidationFailure("No active employees in this branch for this period.", code="no_employees")
        over = defaultdict(dict)
        for o in EmployeeComponentAmount.objects.unscoped().filter(employee__in=staff):
            over[o.employee_id][o.code] = o.amount
        Payslip.objects.unscoped().filter(run=run).delete()
        totals = defaultdict(lambda: ZERO)
        for e in staff:
            figs, lines = _slip(run, rs, comps, bands, e, over[e.pk])
            slip = Payslip.objects.unscoped().create(run=run, employee=e, **figs)
            PayslipLine.objects.unscoped().bulk_create([PayslipLine(payslip=slip, **ln) for ln in lines])
            for k, v in figs.items():
                totals[k] += v
        run.total_gross, run.total_deductions, run.total_tax, run.total_net, run.total_employer = (
            totals["gross"], totals["deductions"], totals["tax"], totals["net"], totals["employer_cost"])
        run.status = "calculated"
        with status_change(actor, 'calculated'):
            run.save()
        audit.record(action="payroll.run.calculated", actor=actor, obj=run, after={"employees": len(staff), "net": str(run.total_net)})
    return run


def approve_run(*, actor, run: PayRun) -> PayRun:
    rbac.require_perm(actor, APPROVE, run.company_id, run.branch_id)
    with transaction.atomic():
        run = _lock(run)
        if run.status != "calculated":
            raise Conflict("Only a calculated run can be approved.", code="not_calculated")
        if run.created_by_id == actor.pk:
            raise Conflict("Someone other than the person who prepared the run must approve it.", code="same_person")
        if run.rule_set.status != "reviewed":
            raise Conflict("This run uses payroll rules nobody has reviewed yet.", code="rules_unreviewed")
        run.status, run.approved_by = "approved", actor
        with status_change(actor, 'calculated'):
            run.save()
        audit.record(action="payroll.run.approved", actor=actor, obj=run)
    return run


def _entry(company_id: int, source_type: str, run_id: int) -> JournalEntry | None:
    return JournalEntry.objects.unscoped().filter(company_id=company_id, source_type=source_type, source_id=str(run_id)).first()


def post_run(*, actor, run: PayRun, entry_date: date | None = None) -> PayRun:
    rbac.require_perm(actor, POST, run.company_id, run.branch_id)
    accts = PayrollAccounts.objects.unscoped().filter(company_id=run.company_id).first()
    if accts is None:
        raise Conflict("Set the payroll accounts first.", code="payroll_accounts_missing")
    with transaction.atomic():
        run = _lock(run)
        if run.status != "approved":
            raise Conflict("Only an approved run can be posted.", code="not_approved")
        debit, credit = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
        for ln in PayslipLine.objects.unscoped().filter(payslip__run=run):
            if ln.kind in ("earning", "employer"):
                debit[ln.expense_account_id] += ln.amount
            if ln.kind in ("deduction", "employer"):
                credit[ln.liability_account_id] += ln.amount
        credit[accts.tax_payable_id] += run.total_tax
        credit[accts.net_pay_payable_id] += run.total_net
        if sum(debit.values(), ZERO) != sum(credit.values(), ZERO):
            raise ValidationFailure("The pay run does not balance. Calculate it again.", code="unbalanced")
        post_entry(actor=actor, company=run.company, branch=run.branch, entry_date=entry_date or run.period_end, source_type="pay_run", source_id=str(run.pk), memo=run.reference,
                   lines=[JLine(a, debit=v, description=run.reference) for a, v in debit.items() if v] + [JLine(a, credit=v, description=run.reference) for a, v in credit.items() if v])
        run.status, run.posted_on = "posted", entry_date or run.period_end
        with status_change(actor, 'calculated'):
            run.save()
        audit.record(action="payroll.run.posted", actor=actor, obj=run, after={"gross": str(run.total_gross), "net": str(run.total_net)})
    return run


def pay_run(*, actor, run: PayRun, from_account_id: int, entry_date: date | None = None) -> PayRun:
    rbac.require_perm(actor, PAY, run.company_id, run.branch_id)
    bank = account(run.company_id, from_account_id, "Paid from", {"asset"})
    accts = PayrollAccounts.objects.unscoped().filter(company_id=run.company_id).first()
    with transaction.atomic():
        run = _lock(run)
        if run.status != "posted" or accts is None:
            raise Conflict("Only a posted run can be paid.", code="not_posted")
        post_entry(actor=actor, company=run.company, branch=run.branch, entry_date=entry_date or run.posted_on or run.period_end, source_type="pay_run_payment", source_id=str(run.pk),
                   memo=f"{run.reference} net pay", lines=[JLine(accts.net_pay_payable_id, debit=run.total_net, description=run.reference), JLine(bank.pk, credit=run.total_net, description=run.reference)])
        run.status, run.paid_account = "paid", bank
        with status_change(actor, 'calculated'):
            run.save()
        audit.record(action="payroll.run.paid", actor=actor, obj=run, after={"net": str(run.total_net)})
    return run


def reverse_run(*, actor, run: PayRun, reason: str) -> PayRun:
    rbac.require_perm(actor, REVERSE, run.company_id, run.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to reverse a pay run.", code="reason_required")
    with transaction.atomic():
        run = _lock(run)
        if run.status not in ("posted", "paid"):
            raise Conflict("Only a posted or paid run can be reversed.", code="not_posted")
        for src in ("pay_run_payment", "pay_run"):
            e = _entry(run.company_id, src, run.pk)
            if e is not None:
                reverse_entry(actor=actor, entry=e, reason=reason, entry_date=e.entry_date)
        run.status, run.reason = "reversed", reason
        with status_change(actor, 'calculated'):
            run.save()
        audit.record(action="payroll.run.reversed", actor=actor, obj=run, extra={"reason": reason})
    return run


def cancel_run(*, actor, run: PayRun, reason: str) -> PayRun:
    rbac.require_perm(actor, PREPARE, run.company_id, run.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to cancel a pay run.", code="reason_required")
    with transaction.atomic():
        run = _lock(run)
        if run.status not in ("draft", "calculated", "approved"):
            raise Conflict("A posted run is reversed, not cancelled.", code="not_cancellable")
        run.status, run.reason = "cancelled", reason
        with status_change(actor, 'calculated'):
            run.save()
        audit.record(action="payroll.run.cancelled", actor=actor, obj=run, extra={"reason": reason})
    return run


def reproduce_run(run: PayRun) -> list[dict]:
    """Work every payslip of a run out again from what the run kept: its own rule set (reviewed rule sets never change), each payslip's stored basic pay and the
    fixed amounts on its lines. Returns the payslips that do not come out the same (an empty list means the run reproduces exactly), whatever has changed since."""
    from types import SimpleNamespace

    rs = run.rule_set
    comps = list(PayComponent.objects.unscoped().filter(rule_set=rs).order_by("pk"))
    bands = list(TaxBand.objects.unscoped().filter(rule_set=rs).order_by("lower"))
    fixed = {c.code for c in comps if c.calc == "fixed"}
    drift = []
    for p in Payslip.objects.unscoped().filter(run=run).select_related("employee"):
        stored = list(PayslipLine.objects.unscoped().filter(payslip=p).order_by("pk").values_list("code", "kind", "amount"))
        over = {code: amt for code, kind, amt in stored if code in fixed}
        stand_in = SimpleNamespace(monthly_basic=p.basic, code=p.employee.code)
        figs, lines = _slip(run, rs, comps, bands, stand_in, over)
        redone = [(ln["code"], ln["kind"], ln["amount"]) for ln in lines]
        same = all(getattr(p, k) == v for k, v in figs.items()) and redone == stored
        if not same:
            drift.append({"payslip": p.pk, "employee": p.employee.code})
    return drift
