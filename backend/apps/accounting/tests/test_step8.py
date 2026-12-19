"""Step 8: tax rule sets, expenses, petty cash, fixed assets, budgets, period reopen approval, manual journals, accountant review."""
from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.accounting.models import Account, FiscalPeriod, JournalEntry, JournalLine
from apps.accounting.selectors import statements
from apps.accounting.services import assets, budgets, expenses, periods, posting, taxrules
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalRequest
from apps.core.services import approvals

from .conftest import D

pytestmark = pytest.mark.django_db


@pytest.fixture
def second(make_user, roles, grant, company):
    return grant(make_user("second@x.com"), roles["admin"], company).user  # a different finance person


@pytest.fixture
def more(company, coa, boss):
    """Accounts the chart import does not have."""
    def mk(code, name, typ):
        return Account.objects.unscoped().create(company=company, code=code, name=name, type=typ, is_postable=True, is_active=True)
    return {"wht": mk("2200", "WHT payable", "liability"), "petty": mk("1110", "Petty cash", "asset"), "ppe": mk("1500", "Equipment", "asset"),
            "accum": mk("1590", "Accumulated depreciation", "asset"), "dep": mk("5300", "Depreciation", "expense"), "rent": mk("5200", "Rent", "expense"),
            "bank": mk("1120", "Bank", "asset")}


@pytest.fixture
def periods3(company, boss):
    return [periods.create_period(actor=boss, company=company, name=f"2026-{m}", start=date(2026, m, 1), end=date(2026, m, 30 if m in (9, 11) else 31)) for m in (9, 10, 11)]


@pytest.fixture
def expense_policy(boss, company, roles):
    return approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "expense", "name": "expense"},
                                 steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}])


def fund_bank(post, coa, more, amount="100000"):
    post([dr(more["bank"], amount), cr(coa["3000"], amount)])


def dr(a, v, **kw):
    from apps.accounting.services.posting import JLine
    return JLine(account_id=a.pk, debit=D(v), credit=D(0), **kw)


def cr(a, v, **kw):
    from apps.accounting.services.posting import JLine
    return JLine(account_id=a.pk, debit=D(0), credit=D(v), **kw)


def approve(obj_id, who, doc="expense"):
    req = ApprovalRequest.objects.unscoped().get(doc_type=doc, doc_id=str(obj_id))
    approvals.decide(actor=who, request_id=req.pk, decision="approve")


def mkexp(boss, company, more, amount="10000", **kw):
    args = dict(actor=boss, company=company, branch=None, expense_date=date(2026, 11, 10), payee="Landlord", account_id=more["rent"].pk, amount=amount,
                pay_from_id=more["bank"].pk, receipt_ref="R-1")
    args.update(kw)
    return expenses.create_expense(**args)


# ---- tax rules: typed in, reviewed by someone else, never edited once reviewed --------------------------------------
def test_a_rule_needs_a_source_and_a_different_reviewer_and_is_then_locked(boss, second, company, more):
    with pytest.raises(ValidationFailure) as x:
        taxrules.create_rule(actor=boss, company=company, kind="wht", name="WHT rent", rate_percent="10", effective_from=date(2026, 1, 1), source_note=" ", account_id=more["wht"].pk)
    assert x.value.code == "source_required"
    r = taxrules.create_rule(actor=boss, company=company, kind="wht", name="WHT rent", rate_percent="10", effective_from=date(2026, 1, 1), source_note="Accountant, 5 Jan", account_id=more["wht"].pk)
    with pytest.raises(Conflict) as x:
        taxrules.review(actor=boss, rule=r)
    assert x.value.code == "same_person"
    taxrules.review(actor=second, rule=r)
    with pytest.raises(Conflict) as x:
        taxrules.update_draft(actor=boss, rule=r, rate_percent="12")
    assert x.value.code == "rule_locked"


def test_no_rate_is_built_in_and_an_unreviewed_rule_is_not_in_force(boss, company, more):
    with pytest.raises(Conflict) as x:
        taxrules.active_rule(company.pk, "wht", "WHT rent", date(2026, 11, 1))
    assert x.value.code == "no_reviewed_rule"
    taxrules.create_rule(actor=boss, company=company, kind="wht", name="WHT rent", rate_percent="10", effective_from=date(2026, 1, 1), source_note="x", account_id=more["wht"].pk)
    with pytest.raises(Conflict):
        taxrules.active_rule(company.pk, "wht", "WHT rent", date(2026, 11, 1))


def test_a_rule_changed_mid_year_does_not_change_earlier_periods(boss, second, company, more, coa, period, post, expense_policy, approver):
    fund_bank(post, coa, more)
    r1 = taxrules.create_rule(actor=boss, company=company, kind="wht", name="WHT rent", rate_percent="10", effective_from=date(2026, 1, 1), source_note="a", account_id=more["wht"].pk)
    taxrules.review(actor=second, rule=r1)
    e1 = mkexp(boss, company, more, wht_rule_id=r1.pk)
    expenses.submit_expense(actor=boss, expense=e1)
    approve(e1.pk, approver)
    e1 = expenses.post_expense(actor=boss, expense=expenses.Expense.objects.unscoped().get(pk=e1.pk))
    assert e1.wht_percent == D("10") and e1.wht_amount == D("1000")
    r2 = taxrules.create_rule(actor=boss, company=company, kind="wht", name="WHT rent", rate_percent="5", effective_from=date(2026, 11, 20), source_note="new circular", account_id=more["wht"].pk)
    taxrules.review(actor=second, rule=r2)
    assert taxrules.active_rule(company.pk, "wht", "WHT rent", date(2026, 11, 10)).rate_percent == D("10")
    assert taxrules.active_rule(company.pk, "wht", "WHT rent", date(2026, 11, 25)).rate_percent == D("5")
    e1.refresh_from_db()
    assert e1.wht_percent == D("10")  # already posted: untouched


# ---- expenses -----------------------------------------------------------------------------------------------------
def test_an_expense_needs_a_receipt_or_a_reason(boss, company, more, coa):
    with pytest.raises(ValidationFailure) as x:
        mkexp(boss, company, more, receipt_ref="")
    assert x.value.code == "receipt_required"
    assert mkexp(boss, company, more, receipt_ref="", no_receipt_reason="market trader").pk


def test_posting_an_expense_needs_approval_from_someone_else_and_makes_one_balanced_journal(boss, company, more, coa, period, post, expense_policy, approver):
    fund_bank(post, coa, more)
    e = mkexp(boss, company, more)
    with pytest.raises(Conflict) as x:
        expenses.post_expense(actor=boss, expense=e)
    assert x.value.code == "not_approved"
    expenses.submit_expense(actor=boss, expense=e)
    e.refresh_from_db()
    assert e.status == "pending_approval"
    with pytest.raises((Conflict, PermissionFailure, ValidationFailure)):
        approvals.decide(actor=boss, request_id=ApprovalRequest.objects.unscoped().get(doc_type="expense", doc_id=str(e.pk)).pk, decision="approve")  # preparer never approves
    approve(e.pk, approver)
    e.refresh_from_db()
    assert e.status == "approved"
    e = expenses.post_expense(actor=boss, expense=e)
    je = JournalEntry.objects.unscoped().get(pk=e.journal_id)
    assert je.total_debit == je.total_credit == D("10000")
    assert JournalLine.objects.unscoped().get(entry=je, account=more["rent"]).debit == D("10000")


def test_no_approval_policy_blocks_submission(boss, company, more, coa):
    e = mkexp(boss, company, more)
    with pytest.raises(Conflict) as x:
        expenses.submit_expense(actor=boss, expense=e)
    assert x.value.code == "no_approval_policy"


def test_withholding_needs_a_reviewed_rule_and_a_closed_period_refuses_posting(boss, second, company, more, coa, period, post, expense_policy, approver):
    fund_bank(post, coa, more)
    rule = taxrules.create_rule(actor=boss, company=company, kind="wht", name="WHT rent", rate_percent="10", effective_from=date(2026, 1, 1), source_note="a", account_id=more["wht"].pk)
    e = mkexp(boss, company, more, wht_rule_id=rule.pk)
    expenses.submit_expense(actor=boss, expense=e)
    approve(e.pk, approver)
    with pytest.raises(Conflict) as x:  # rule typed but not reviewed
        expenses.post_expense(actor=boss, expense=expenses.Expense.objects.unscoped().get(pk=e.pk))
    assert x.value.code == "no_reviewed_rule"
    taxrules.review(actor=second, rule=rule)
    periods.close_period(actor=boss, period=period)
    with pytest.raises(Conflict) as x:
        expenses.post_expense(actor=boss, expense=expenses.Expense.objects.unscoped().get(pk=e.pk))
    assert x.value.code == "period_closed"
    assert not JournalEntry.objects.unscoped().filter(source_type="expense").exists()


def test_reversal_creates_an_opposite_journal_and_leaves_the_original(boss, company, more, coa, period, post, expense_policy, approver):
    fund_bank(post, coa, more)
    e = mkexp(boss, company, more)
    expenses.submit_expense(actor=boss, expense=e)
    approve(e.pk, approver)
    e = expenses.post_expense(actor=boss, expense=expenses.Expense.objects.unscoped().get(pk=e.pk))
    orig = JournalEntry.objects.unscoped().get(pk=e.journal_id)
    before = list(JournalLine.objects.unscoped().filter(entry=orig).values_list("account_id", "debit", "credit"))
    rev = posting.reverse_entry(actor=boss, entry=orig, reason="wrong payee")
    assert rev.reverses_id == orig.pk and rev.total_debit == orig.total_debit
    assert list(JournalLine.objects.unscoped().filter(entry=orig).values_list("account_id", "debit", "credit")) == before
    flipped = {(a, c, d) for a, d, c in before}
    assert {(ln.account_id, ln.debit, ln.credit) for ln in JournalLine.objects.unscoped().filter(entry=rev)} == flipped


# ---- petty cash ---------------------------------------------------------------------------------------------------
def test_petty_cash_float_spend_and_replenishment(boss, company, more, coa, period, post, expense_policy, approver):
    fund_bank(post, coa, more)
    fund = expenses.create_fund(actor=boss, company=company, name="Front desk", account_id=more["petty"].pk, custodian=boss, float_amount="5000")
    assert expenses.replenish(actor=boss, fund=fund, from_account_id=more["bank"].pk, entry_date=date(2026, 11, 2)).amount == D("5000")  # fills the empty fund to its float
    with pytest.raises(Conflict) as x:
        expenses.replenish(actor=boss, fund=fund, from_account_id=more["bank"].pk, entry_date=date(2026, 11, 2))
    assert x.value.code == "nothing_to_replenish"
    assert expenses.balance(fund) == D("5000")
    e = mkexp(boss, company, more, amount="1200", pay_from_id=None, petty_fund_id=fund.pk)
    expenses.submit_expense(actor=boss, expense=e)
    approve(e.pk, approver)
    expenses.post_expense(actor=boss, expense=expenses.Expense.objects.unscoped().get(pk=e.pk))
    assert expenses.balance(fund) == D("3800")
    r = expenses.replenish(actor=boss, fund=fund, from_account_id=more["bank"].pk, entry_date=date(2026, 11, 20))
    assert r.amount == D("1200") and expenses.balance(fund) == D("5000")


def test_petty_cash_cannot_spend_more_than_it_holds(boss, company, more, coa, period, post, expense_policy, approver):
    fund = expenses.create_fund(actor=boss, company=company, name="Small", account_id=more["petty"].pk, custodian=boss, float_amount="500")
    e = mkexp(boss, company, more, amount="100", pay_from_id=None, petty_fund_id=fund.pk)
    expenses.submit_expense(actor=boss, expense=e)
    approve(e.pk, approver)
    with pytest.raises(Conflict) as x:
        expenses.post_expense(actor=boss, expense=expenses.Expense.objects.unscoped().get(pk=e.pk))
    assert x.value.code == "insufficient_float"


# ---- fixed assets -------------------------------------------------------------------------------------------------
def mkasset(boss, company, more, **kw):
    a = dict(actor=boss, company=company, branch=None, code="A1", name="Generator", cost="120000", salvage_value="12000", life_months=12, in_service_date=date(2026, 9, 5),
             asset_account_id=more["ppe"].pk, accumulated_account_id=more["accum"].pk, expense_account_id=more["dep"].pk)
    a.update(kw)
    return assets.create_asset(**a)


def test_an_unreviewed_asset_does_not_depreciate_and_reviewer_must_differ(boss, second, company, more, periods3):
    a = mkasset(boss, company, more)
    with pytest.raises(Conflict) as x:
        assets.review_asset(actor=boss, asset=a)
    assert x.value.code == "same_person"
    with pytest.raises(Conflict) as x:
        assets.run_depreciation(actor=boss, company=company, period=periods3[0])
    assert x.value.code == "nothing_to_depreciate"
    assets.review_asset(actor=second, asset=a)


def test_depreciation_is_one_balanced_journal_per_run_and_runs_once(boss, second, company, more, periods3):
    a, b = mkasset(boss, company, more), mkasset(boss, company, more, code="A2", name="Van", cost="60000", salvage_value="0", life_months=10)
    assets.review_asset(actor=second, asset=a)
    assets.review_asset(actor=second, asset=b)
    run = assets.run_depreciation(actor=boss, company=company, period=periods3[0])
    assert run.total == D("9000") + D("6000")
    je = JournalEntry.objects.unscoped().get(pk=run.journal_id)
    assert je.total_debit == je.total_credit == D("15000")
    assert JournalEntry.objects.unscoped().filter(source_type="depreciation_run").count() == 1
    again = assets.run_depreciation(actor=boss, company=company, period=periods3[0])
    assert again.pk == run.pk and JournalEntry.objects.unscoped().filter(source_type="depreciation_run").count() == 1
    a.refresh_from_db()
    assert a.accumulated == D("9000")


def test_depreciation_goes_in_order_stops_at_salvage_and_a_closed_period_refuses(boss, second, company, more, periods3):
    sep, octo, nov = periods3
    a = mkasset(boss, company, more, cost="30000", salvage_value="10000", life_months=3)  # 6,666.6667 a month
    assets.review_asset(actor=second, asset=a)
    with pytest.raises(Conflict) as x:
        assets.run_depreciation(actor=boss, company=company, period=octo)
    assert x.value.code == "earlier_period_not_run"
    assets.run_depreciation(actor=boss, company=company, period=sep)
    assets.run_depreciation(actor=boss, company=company, period=octo)
    for p in (sep, octo, nov):
        periods.close_period(actor=boss, period=FiscalPeriod.objects.unscoped().get(pk=p.pk))
    with pytest.raises(Conflict) as x:
        assets.run_depreciation(actor=boss, company=company, period=nov)
    assert x.value.code == "period_closed"
    a.refresh_from_db()
    assert a.accumulated == D("13333.3334")


def test_the_last_month_is_capped_so_cost_less_salvage_is_never_passed(boss, second, company, more, periods3):
    a = mkasset(boss, company, more, cost="30000", salvage_value="10000", life_months=3)
    assets.review_asset(actor=second, asset=a)
    for p in periods3:
        assets.run_depreciation(actor=boss, company=company, period=p)
    a.refresh_from_db()
    assert a.accumulated == D("20000.0000")


# ---- budgets ------------------------------------------------------------------------------------------------------
def test_budget_actual_comes_from_posted_journals_and_approval_needs_a_second_person(boss, second, company, more, coa, period, post):
    b = budgets.create_budget(actor=boss, company=company, name="FY26", start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))
    budgets.set_lines(actor=boss, budget=b, lines=[{"account": more["rent"].pk, "period": period.pk, "amount": "8000"}, {"account": coa["4100"].pk, "period": period.pk, "amount": "50000"}])
    with pytest.raises(Conflict) as x:
        budgets.approve(actor=boss, budget=b)
    assert x.value.code == "same_person"
    budgets.approve(actor=second, budget=b)
    with pytest.raises(Conflict) as x:
        budgets.set_lines(actor=boss, budget=b, lines=[])
    assert x.value.code == "budget_locked"
    fund_bank(post, coa, more)
    post([dr(more["rent"], "9500"), cr(more["bank"], "9500")])
    post([dr(more["bank"], "40000"), cr(coa["4100"], "40000")])
    out = budgets.vs_actual(boss, b)
    rent = next(r for r in out["lines"] if r["account_code"] == "5200")
    sales = next(r for r in out["lines"] if r["account_code"] == "4100")
    assert (rent["actual"], rent["variance"]) == ("9500.0000", "1500.0000")
    assert (sales["actual"], sales["variance"]) == ("40000.0000", "-10000.0000")


def test_budget_lines_must_sit_in_the_budget_dates_and_on_income_or_expense(boss, company, more, coa, periods3):
    b = budgets.create_budget(actor=boss, company=company, name="Q4", start_date=date(2026, 10, 1), end_date=date(2026, 11, 30))
    with pytest.raises(ValidationFailure) as x:
        budgets.set_lines(actor=boss, budget=b, lines=[{"account": more["rent"].pk, "period": periods3[0].pk, "amount": "1"}])
    assert x.value.code == "bad_period"
    with pytest.raises(ValidationFailure) as x:
        budgets.set_lines(actor=boss, budget=b, lines=[{"account": more["bank"].pk, "period": periods3[1].pk, "amount": "1"}])
    assert x.value.code == "bad_account"


# ---- reopening a period -------------------------------------------------------------------------------------------
def test_reopening_needs_an_approved_request_and_one_approval_reopens_once(boss, company, period, reopen_ok):
    periods.close_period(actor=boss, period=period)
    with pytest.raises(Conflict) as x:
        periods.reopen_period(actor=boss, period=period, reason="late invoice")
    assert x.value.code == "reopen_not_approved"
    reopen_ok(period, "late invoice")
    periods.reopen_period(actor=boss, period=period, reason="late invoice")
    periods.close_period(actor=boss, period=FiscalPeriod.objects.unscoped().get(pk=period.pk))
    with pytest.raises(Conflict) as x:
        periods.reopen_period(actor=boss, period=period, reason="again")
    assert x.value.code == "reopen_not_approved"


def test_a_refused_reopen_request_does_not_reopen(boss, approver, company, period, roles):
    approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "period_reopen", "name": "r"}, steps=[{"order": 1, "name": "F", "approver_role": roles["approver1"]}])
    periods.close_period(actor=boss, period=period)
    r = periods.request_reopen(actor=boss, period=period, reason="please")
    req = ApprovalRequest.objects.unscoped().get(doc_type="period_reopen", doc_id=str(r.pk))
    approvals.decide(actor=approver, request_id=req.pk, decision="reject")
    with pytest.raises(Conflict):
        periods.reopen_period(actor=boss, period=period, reason="please")


# ---- manual journal, accountant review, statements tie to the ledger ------------------------------------------------
def client(u):
    c = APIClient()
    c.force_authenticate(u)
    return c


def test_manual_journal_must_balance_have_a_memo_and_is_idempotent(boss, company, more, coa, period):
    c = client(boss)
    body = {"company": company.pk, "entry_date": "2026-11-12", "memo": "Opening balance fix", "client_key": "k1",
            "lines": [{"account": more["bank"].pk, "debit": "500", "credit": "0"}, {"account": coa["3000"].pk, "debit": "0", "credit": "500"}]}
    r = c.post("/api/v1/accounting/manual-journal/", body, format="json")
    assert r.status_code == 201, r.content
    assert c.post("/api/v1/accounting/manual-journal/", body, format="json").json()["id"] == r.json()["id"]
    bad = {**body, "client_key": "k2", "lines": [{"account": more["bank"].pk, "debit": "500", "credit": "0"}, {"account": coa["3000"].pk, "debit": "0", "credit": "400"}]}
    assert c.post("/api/v1/accounting/manual-journal/", bad, format="json").status_code in (400, 409)
    assert c.post("/api/v1/accounting/manual-journal/", {**body, "client_key": "k3", "memo": " "}, format="json").status_code == 400
    assert JournalEntry.objects.unscoped().filter(source_type="manual").count() == 1


def test_the_accountant_review_is_recorded_and_starts_unrecorded(boss, company, coa):
    c = client(boss)
    assert c.get(f"/api/v1/accounting/chart-review/?company={company.pk}").json()["reviewed"] is False
    r = c.post("/api/v1/accounting/chart-review/", {"company": company.pk, "reviewer_name": "A. Adeyemi, ICAN", "reviewed_on": "2026-12-01", "note": "ok"}, format="json")
    assert r.status_code == 201
    assert c.get(f"/api/v1/accounting/chart-review/?company={company.pk}").json()["reviewer_name"] == "A. Adeyemi, ICAN"
    assert c.post("/api/v1/accounting/chart-review/", {"company": company.pk, "reviewer_name": " ", "reviewed_on": "2026-12-01"}, format="json").status_code == 400


def test_statements_equal_the_ledger_after_expenses_and_depreciation(boss, second, company, more, coa, periods3, post, expense_policy, approver):
    post([dr(more["bank"], "200000", ), cr(coa["3000"], "200000")], entry_date=date(2026, 11, 1))
    post([dr(more["ppe"], "120000"), cr(more["bank"], "120000")], entry_date=date(2026, 11, 2))
    post([dr(more["bank"], "30000"), cr(coa["4100"], "30000")], entry_date=date(2026, 11, 3))
    e = mkexp(boss, company, more, amount="4000")
    expenses.submit_expense(actor=boss, expense=e)
    approve(e.pk, approver)
    expenses.post_expense(actor=boss, expense=expenses.Expense.objects.unscoped().get(pk=e.pk))
    a = mkasset(boss, company, more, in_service_date=date(2026, 11, 2))
    assets.review_asset(actor=second, asset=a)
    assets.run_depreciation(actor=boss, company=company, period=periods3[2])
    tb_d = sum(ln.debit for ln in JournalLine.objects.unscoped().filter(entry__company=company))
    tb_c = sum(ln.credit for ln in JournalLine.objects.unscoped().filter(entry__company=company))
    assert tb_d == tb_c
    inc = statements.income_statement(boss, company.pk, start=date(2026, 9, 1), end=date(2026, 11, 30))
    bs = statements.balance_sheet(boss, company.pk, as_of=date(2026, 11, 30))
    net = D(str(inc["net_income"]))
    assert net == D("30000") - D("4000") - D("9000")  # sales less rent less one month of depreciation
    assert bs["balanced"] and bs["total_assets"] == bs["total_liabilities"] + bs["total_equity"] and bs["current_earnings"] == net
    assert bs["total_assets"] == D("200000") - D("120000") + D("30000") - D("4000") + D("120000") - D("9000")


# ---- permissions over HTTP ----------------------------------------------------------------------------------------
def test_endpoints_refuse_people_without_the_permission(make_user, roles, grant, company, more, boss):
    nobody = grant(make_user("nobody@x.com"), roles["creator"], company).user
    c = client(nobody)
    assert c.get(f"/api/v1/accounting/tax-rules/?company={company.pk}").status_code == 403
    assert c.get(f"/api/v1/accounting/expenses/?company={company.pk}").status_code == 403
    assert c.post("/api/v1/accounting/depreciation/", {"company": company.pk, "period": 1}, format="json").status_code == 403
    assert c.get(f"/api/v1/accounting/budgets/?company={company.pk}").status_code == 403
    assert client(boss).get(f"/api/v1/accounting/tax-rules/?company={company.pk}").status_code == 200


def test_expense_api_round_trip(boss, approver, company, more, coa, period, post, expense_policy):
    fund_bank(post, coa, more)
    c = client(boss)
    r = c.post("/api/v1/accounting/expenses/", {"company": company.pk, "expense_date": "2026-11-10", "payee": "Landlord", "account": more["rent"].pk, "amount": "2500",
                                                 "pay_from": more["bank"].pk, "receipt_ref": "R-9"}, format="json")
    assert r.status_code == 201, r.content
    eid = r.json()["id"]
    assert c.post(f"/api/v1/accounting/expenses/{eid}/submit/", {}, format="json").json()["status"] == "pending_approval"
    approve(eid, approver)
    assert c.post(f"/api/v1/accounting/expenses/{eid}/post/", {}, format="json").json()["status"] == "posted"
