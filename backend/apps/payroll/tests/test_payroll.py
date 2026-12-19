"""Payroll with made-up rates: rule sets reviewed by someone else, pay runs approved by someone else, ledger balanced to the payslips."""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import JournalLine
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.payroll.models import Payslip, PayslipLine
from apps.payroll.services import employees, rules, runs
from apps.payroll.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
D = Decimal


def gl(code):
    return sum((ln.debit - ln.credit for ln in JournalLine.objects.unscoped().filter(account__code=code)), D(0))


def slip(run):
    return Payslip.objects.unscoped().get(run=run)


# --- rule sets -----------------------------------------------------------------------------------------------
def test_bands_must_run_on_from_zero_without_gaps(company, boss, coa):
    kw = dict(actor=boss, company=company, name="x", valid_from=date(2026, 1, 1), valid_to=None, basic_account_id=coa["5100"].pk)
    with pytest.raises(ValidationFailure) as e:
        rules.create_rule_set(**kw, bands=[rules.BandIn("10", "100", "5")])
    assert e.value.code == "bands_not_contiguous"
    with pytest.raises(ValidationFailure) as e:
        rules.create_rule_set(**kw, bands=[rules.BandIn("0", "100", "5"), rules.BandIn("200", None, "9")])
    assert e.value.code == "bands_not_contiguous"
    with pytest.raises(ValidationFailure) as e:
        rules.create_rule_set(**kw, bands=[rules.BandIn("0", None, "5"), rules.BandIn("0", "100", "9")])
    assert e.value.code in ("bands_not_contiguous", "bad_band")


def test_a_percent_component_needs_its_percentage_and_the_right_accounts(company, boss, coa):
    kw = dict(actor=boss, company=company, name="x", valid_from=date(2026, 1, 1), valid_to=None, basic_account_id=coa["5100"].pk)
    with pytest.raises(ValidationFailure) as e:
        rules.create_rule_set(**kw, components=[rules.CompIn("P", "Pension", "deduction", "percent_of_basic", liability_account_id=coa["2300"].pk)])
    assert e.value.code == "rate_required"
    with pytest.raises(ValidationFailure) as e:
        rules.create_rule_set(**kw, components=[rules.CompIn("P", "Pension", "deduction", "percent_of_basic", rate="5", liability_account_id=coa["5200"].pk)])
    assert e.value.code == "account_type_mismatch"
    with pytest.raises(ValidationFailure) as e:
        rules.create_rule_set(**kw, components=[rules.CompIn("H", "Housing", "earning", "percent_of_gross", rate="5", expense_account_id=coa["5200"].pk)])
    assert e.value.code == "bad_calc"


def test_the_person_who_wrote_the_rules_cannot_review_them_and_a_source_note_is_needed(company, boss, second, rule_set, coa):
    with pytest.raises(Conflict) as e:
        rules.review_rule_set(actor=boss, rule_set=rule_set)
    assert e.value.code == "same_person"
    bare = rules.create_rule_set(actor=boss, company=company, name="bare", valid_from=date(2027, 1, 1), valid_to=None, basic_account_id=coa["5100"].pk)
    with pytest.raises(ValidationFailure) as e:
        rules.review_rule_set(actor=second, rule_set=bare)
    assert e.value.code == "source_required"


def test_a_reviewed_rule_set_cannot_change_but_can_be_copied(boss, reviewed):
    with pytest.raises(Conflict) as e:
        rules.update_rule_set(actor=boss, rule_set=reviewed, components=[], bands=[])
    assert e.value.code == "rule_set_reviewed"
    c = rules.copy_rule_set(actor=boss, rule_set=reviewed, name="TEST-ONLY v2", valid_from=date(2027, 1, 1))
    assert c.status == "draft" and c.components.unscoped().count() == 4 and c.bands.unscoped().count() == 3


def test_two_reviewed_rule_sets_cannot_cover_the_same_dates(company, boss, second, reviewed, coa):
    other = rules.create_rule_set(actor=boss, company=company, name="other", valid_from=date(2026, 6, 1), valid_to=None, basic_account_id=coa["5100"].pk, source_note="n")
    with pytest.raises(Conflict) as e:
        rules.review_rule_set(actor=second, rule_set=other)
    assert e.value.code == "overlap"


# --- the calculation -----------------------------------------------------------------------------------------
def test_the_payslip_works_out_earnings_deductions_tax_and_net_from_the_rules(run):
    s = slip(run)
    # basic 100,000 + housing 20,000 + transport 5,000 = gross 125,000 ; pensionable = 120,000 -> pension 12,000
    assert (s.basic, s.gross, s.deductions) == (D(100000), D(125000), D(12000))
    # taxable pay = 125,000 - 12,000 = 113,000 a month = 1,356,000 a year ; less fixed relief 12,000 = 1,344,000
    # tax = 120,000 x 10% + 120,000 x 20% + (1,344,000 - 240,000) x 30% = 12,000 + 24,000 + 331,200 = 367,200 a year = 30,600 a month
    assert s.tax == D(30600) and s.net == D(125000 - 12000 - 30600) and s.employer_cost == D("6250.0000")
    assert (run.total_gross, run.total_net, run.status) == (D(125000), D(82400), "calculated")


def test_an_employees_own_amount_replaces_the_rule_sets_default(company, boss, run, staff):
    employees.update_employee(actor=boss, employee=staff, component_amounts={"transport": "0"})
    r = runs.calculate_run(actor=boss, run=run)
    assert r.total_gross == D(120000)  # transport zero


def test_calculating_again_replaces_the_payslips_instead_of_doubling_them(boss, run, staff):
    runs.calculate_run(actor=boss, run=run)
    assert Payslip.objects.unscoped().filter(run=run).count() == 1 and PayslipLine.objects.unscoped().filter(payslip__run=run, kind="earning").count() == 3


def test_a_run_with_no_bands_and_no_relief_charges_no_tax(company, branch_a, boss, second, coa, staff, accounts):
    rs = rules.create_rule_set(actor=boss, company=company, name="no tax", valid_from=date(2026, 1, 1), valid_to=None, basic_account_id=coa["5100"].pk, source_note="n")
    r, _ = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=rs, client_key="nt")
    r = runs.calculate_run(actor=boss, run=r)
    assert (r.total_tax, r.total_net) == (D(0), D(100000))


def test_deductions_larger_than_pay_stop_the_calculation(company, boss, branch_a, coa, staff, accounts):
    rs = rules.create_rule_set(actor=boss, company=company, name="big", valid_from=date(2026, 1, 1), valid_to=None, basic_account_id=coa["5100"].pk, source_note="n",
                               components=[rules.CompIn("LOAN", "Loan", "deduction", "fixed", amount="150000", liability_account_id=coa["2300"].pk)])
    r, _ = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=rs, client_key="big")
    with pytest.raises(ValidationFailure) as e:
        runs.calculate_run(actor=boss, run=r)
    assert e.value.code == "net_negative"


def test_only_staff_working_in_the_period_are_paid(company, branch_a, boss, reviewed, staff, accounts):
    employees.create_employee(actor=boss, company=company, branch=branch_a, code="e2", full_name="Left", start_date=date(2024, 1, 1), monthly_basic="1")
    e3 = employees.create_employee(actor=boss, company=company, branch=branch_a, code="e3", full_name="Future", start_date=date(2027, 1, 1), monthly_basic="1")
    employees.update_employee(actor=boss, employee=employees.Employee.objects.unscoped().get(code="E2"), end_date=date(2026, 6, 30))
    r, _ = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=reviewed, client_key="p")
    runs.calculate_run(actor=boss, run=r)
    assert [s.employee.code for s in Payslip.objects.unscoped().filter(run=r).select_related("employee")] == ["E1"] and e3.code == "E3"


# --- controls --------------------------------------------------------------------------------------------------
def test_the_person_who_prepared_a_run_cannot_approve_it(boss, second, run):
    with pytest.raises(Conflict) as e:
        runs.approve_run(actor=boss, run=run)
    assert e.value.code == "same_person"
    assert runs.approve_run(actor=second, run=run).status == "approved"


def test_a_run_on_unreviewed_rules_cannot_be_approved(company, branch_a, boss, second, rule_set, staff, accounts):
    r, _ = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=rule_set, client_key="u")
    runs.calculate_run(actor=boss, run=r)
    with pytest.raises(Conflict) as e:
        runs.approve_run(actor=second, run=r)
    assert e.value.code == "rules_unreviewed"


def test_runs_cannot_overlap_in_one_branch_and_the_period_must_fit_the_rules(company, branch_a, boss, reviewed, run):
    with pytest.raises(Conflict) as e:
        runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 15), period_end=date(2026, 12, 14), rule_set=reviewed, client_key="o")
    assert e.value.code == "period_overlap"
    with pytest.raises(ValidationFailure) as e:
        runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2025, 12, 1), period_end=date(2025, 12, 31), rule_set=reviewed, client_key="d")
    assert e.value.code == "rule_set_dates"


def test_creating_a_run_twice_with_the_same_key_gives_the_same_run(company, branch_a, boss, reviewed, run):
    again, created = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=reviewed, client_key="r1")
    assert created is False and again.pk == run.pk
    with pytest.raises(Conflict) as e:
        runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 29), rule_set=reviewed, client_key="r1")
    assert e.value.code == "key_reused"


def test_someone_without_payroll_permission_sees_and_does_nothing(make_user, grant, roles, company, run):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        runs.approve_run(actor=u, run=run)


# --- ledger ----------------------------------------------------------------------------------------------------
def post_all(boss, second, run):
    runs.approve_run(actor=second, run=run)
    return runs.post_run(actor=boss, run=run, entry_date=date(2026, 11, 30))


def test_posting_balances_to_the_payslips_and_credits_each_liability(boss, second, run):
    post_all(boss, second, run)
    assert gl("5100") == D(100000) and gl("5200") == D(25000) and gl("5300") == D("6250")  # earnings and employer cost
    assert gl("2300") == D(-12000) and gl("2200") == D(-30600) and gl("2400") == D("-6250") and gl("2100") == D(-82400)
    assert sum((ln.debit - ln.credit for ln in JournalLine.objects.unscoped().all()), D(0)) == D(0)


def test_paying_clears_the_net_pay_liability_and_a_run_cannot_be_posted_twice(boss, second, run, coa):
    post_all(boss, second, run)
    with pytest.raises(Conflict) as e:
        runs.post_run(actor=boss, run=run)
    assert e.value.code == "not_approved"
    r = runs.pay_run(actor=boss, run=run, from_account_id=coa["1100"].pk, entry_date=date(2026, 11, 30))
    assert r.status == "paid" and gl("2100") == D(0) and gl("1100") == D(-82400)


def test_reversing_a_paid_run_undoes_payment_and_posting_and_frees_the_period(company, branch_a, boss, second, run, coa, reviewed):
    post_all(boss, second, run)
    runs.pay_run(actor=boss, run=run, from_account_id=coa["1100"].pk, entry_date=date(2026, 11, 30))
    runs.reverse_run(actor=boss, run=run, reason="wrong month")
    run.refresh_from_db()
    assert run.status == "reversed" and all(gl(c) == D(0) for c in ("5100", "5200", "5300", "2100", "2200", "2300", "2400", "1100"))
    again, created = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=reviewed, client_key="r2")
    assert created


def test_a_posted_run_cannot_be_cancelled_and_cancelling_needs_a_reason(boss, second, run):
    with pytest.raises(ValidationFailure):
        runs.cancel_run(actor=boss, run=run, reason=" ")
    post_all(boss, second, run)
    with pytest.raises(Conflict) as e:
        runs.cancel_run(actor=boss, run=run, reason="x")
    assert e.value.code == "not_cancellable"


def test_without_payroll_accounts_nothing_posts(company, branch_a, boss, second, reviewed, staff):
    r, _ = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=reviewed, client_key="na")
    runs.calculate_run(actor=boss, run=r)
    runs.approve_run(actor=second, run=r)
    with pytest.raises(Conflict) as e:
        runs.post_run(actor=boss, run=r)
    assert e.value.code == "payroll_accounts_missing"


def test_a_change_to_pay_after_posting_does_not_change_the_posted_payslip(boss, second, run, staff):
    post_all(boss, second, run)
    employees.update_employee(actor=boss, employee=staff, monthly_basic="1")
    assert slip(run).basic == D(100000)


def test_an_old_pay_run_reproduces_exactly_after_the_rules_and_the_pay_change(company, boss, second, run, staff, reviewed, coa):
    """Step 9 exit test: change the employee's pay and write new rules; the old run still works out to the same figures, line for line."""
    before = slip(run)
    figs = (before.basic, before.gross, before.deductions, before.tax, before.net, before.employer_cost)
    lines = list(PayslipLine.objects.unscoped().filter(payslip=before).values_list("code", "amount"))
    employees.update_employee(actor=boss, employee=staff, monthly_basic="250000")
    v2 = rules.copy_rule_set(actor=boss, rule_set=reviewed, name="TEST-ONLY v2", valid_from=date(2027, 1, 1))
    rules.update_rule_set(actor=boss, rule_set=v2, components=[rules.CompIn("HOUSING", "Housing", "earning", "percent_of_basic", rate="35", taxable=True, expense_account_id=coa["5200"].pk)],
                          bands=[rules.BandIn("0", None, "5")])
    assert runs.reproduce_run(run) == []
    after = slip(run)
    assert (after.basic, after.gross, after.deductions, after.tax, after.net, after.employer_cost) == figs
    assert list(PayslipLine.objects.unscoped().filter(payslip=after).values_list("code", "amount")) == lines
    # and the check is real: tamper with a stored figure and it is caught
    Payslip.objects.unscoped().filter(pk=after.pk).update(tax=after.tax + 1)
    assert runs.reproduce_run(run) != []
