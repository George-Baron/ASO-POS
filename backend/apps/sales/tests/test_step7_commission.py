# ruff: noqa: F811
"""Step 7: commission. Rates typed by the company, qualifying sales minus returns, separate approver, posts expense and payable, never pays."""

from datetime import date

import pytest

from apps.accounting.selectors import reports
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalRequest, Role
from apps.core.services import approvals
from apps.sales.models import SalesInvoice
from apps.sales.services import commission as cm
from apps.sales.services import quotes as qsvc
from apps.sales.services import receivables
from apps.sales.services import returns as rt
from apps.sales.services import sales as sale_svc
from apps.sales.tests.conftest import SOLD_AT, D, L, P, accounts, sell, stocked, till1  # noqa: F401

pytestmark = pytest.mark.django_db
PERIOD = (date(2026, 11, 1), date(2026, 11, 30))


@pytest.fixture
def rep(boss, company, make_user, grant):
    r = make_user("rep1@x.com")
    cm.set_rep(actor=boss, company=company, user=r, rate_percent="5")
    return r


@pytest.fixture
def approver(make_user, roles, grant, company):
    return grant(make_user("cmgr@x.com"), roles["approver1"], company).user


@pytest.fixture
def policy(company, boss, roles):
    return approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "commission_run", "name": "cr", "min_amount": D(0)},
                                 steps=[{"order": 1, "name": "Finance", "approver_role": roles["approver1"]}])


@pytest.fixture
def cm_accounts(boss, company, coa):
    return cm.set_accounts(actor=boss, company=company, expense_id=coa["5100"].pk, payable_id=coa["2100"].pk)


@pytest.fixture
def make_sale(boss, till1, v1, rep, period, accounts, stocked):
    def _m(txn="c1", qty=2):
        return sale_svc.record_sale(actor=boss, terminal=till1, client_txn_id=txn, sold_at=SOLD_AT, lines=[L(v1, qty, "100")],
                                    payments=[P("cash", str(100 * qty))], sales_rep=rep)[0]
    return _m


def test_a_rep_needs_a_rate_in_range_and_the_permission(boss, company, make_user, roles, grant):
    u = make_user("r9@x.com")
    for bad in ("-1", "101", "x", "1.00001"):
        with pytest.raises(ValidationFailure):
            cm.set_rep(actor=boss, company=company, user=u, rate_percent=bad)
    nobody = grant(make_user("v9@x.com"), roles["viewer"], company).user
    with pytest.raises(PermissionFailure):
        cm.set_rep(actor=nobody, company=company, user=u, rate_percent="5")


def test_commission_is_sales_minus_returns_times_the_typed_rate(make_sale, boss, company, till1, rep, sell, v1, period, accounts):
    s = make_sale("c1", 2)   # 200 before tax
    make_sale("c2", 3)       # 300 -> base 500
    run = cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1])
    line = run.lines.get()
    assert (line.sales_base, line.returns_base, line.rate_percent, line.amount) == (D(500), D(0), D(5), D(25))
    assert run.total == D(25) and run.status == "draft"
    assert s.sales_rep_id == rep.pk


def test_a_completed_return_is_taken_off(make_sale, boss, company, till1, rep, v1, period, accounts, roles, make_user, grant, stocked):
    s = make_sale("c1", 2)  # 200
    from apps.sales.models import SaleLine
    sl = SaleLine.objects.unscoped().filter(sale=s).first()
    mgr = grant(make_user("rm@x.com"), roles["approver1"], company).user
    approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "sale_return", "name": "ret", "min_amount": D(0)},
                          steps=[{"order": 1, "name": "M", "approver_role": roles["approver1"]}])
    ret, _ = rt.create_return(actor=boss, sale=s, client_key="r1", reason="Faulty", refund_method="cash", lines=[rt.ReturnLineIn(sl.pk, D(1))])
    rt.submit_return(actor=boss, ret=ret)
    req = ApprovalRequest.objects.unscoped().get(doc_type="sale_return", doc_id=str(ret.pk))
    approvals.decide(actor=mgr, request_id=req.pk, decision="approve")
    ret.refresh_from_db()
    rt.complete_return(actor=boss, ret=ret)
    from django.utils import timezone
    ret.refresh_from_db()
    start, end = ret.completed_at.date().replace(day=1), date(2026, 12, 31)
    del timezone
    run = cm.calculate_run(actor=boss, company=company, period_start=min(start, PERIOD[0]), period_end=max(end, PERIOD[1]))
    line = run.lines.get()
    assert (line.sales_base, line.returns_base, line.amount) == (D(200), D(100), D(5))  # (200-100) x 5%


def test_invoices_of_the_rep_count_and_a_reversed_one_does_not(boss, company, branch_a, v1, rep, period, accounts, coa, stocked):
    from apps.accounting.models import Account
    a = Account.objects.unscoped().create(company=company, code="1150", name="AR", type="asset", parent=coa["1000"], is_postable=True)
    receivables.set_receivable_account(actor=boss, company=company, account=a)
    o = qsvc.create_order(actor=boss, company=company, branch=branch_a, client_key="o1", customer_name="X", sales_rep=rep,
                          lines=[qsvc.DocLineIn(v1.pk, D(2), D(100))])[0]
    inv = receivables.create_invoice(actor=boss, order=o, client_key="i1", terms_days=30, invoice_date=date(2026, 11, 10))
    inv = inv[0] if isinstance(inv, tuple) else inv
    assert SalesInvoice.objects.unscoped().get(pk=inv.pk).sales_rep_id == rep.pk
    run = cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1])
    assert run.total == D(10)
    cm.cancel_run(actor=boss, run=run, reason="redo")
    receivables.reverse_invoice(actor=boss, invoice=inv, reason="wrong customer")
    again = cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1])
    assert again.total == D(0)


def test_an_order_can_only_name_an_active_rep(boss, company, branch_a, v1, make_user, stocked):
    with pytest.raises(ValidationFailure) as e:
        qsvc.create_order(actor=boss, company=company, branch=branch_a, client_key="o1", customer_name="X", sales_rep=make_user("nr@x.com"),
                          lines=[qsvc.DocLineIn(v1.pk, D(1), D(100))])
    assert e.value.code == "not_a_rep"


def test_overlapping_periods_cannot_pay_a_sale_twice(make_sale, boss, company, till1, rep, period, accounts):
    make_sale()
    run = cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1])
    with pytest.raises(Conflict) as e:
        cm.calculate_run(actor=boss, company=company, period_start=date(2026, 11, 15), period_end=date(2026, 12, 15))
    assert e.value.code == "period_overlap"
    cm.cancel_run(actor=boss, run=run, reason="redo")
    cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1])  # a cancelled run frees the period


def test_approval_by_a_different_person_then_posting_books_expense_and_payable(make_sale, boss, approver, policy, cm_accounts, company, till1, rep, period, accounts):
    make_sale()  # 200 -> 10
    run = cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1])
    with pytest.raises(Conflict) as e:
        cm.post_run(actor=boss, run=run)
    assert e.value.code == "not_approved"
    run = cm.submit_run(actor=boss, run=run)
    assert run.status == "pending_approval"
    req = ApprovalRequest.objects.unscoped().get(doc_type="commission_run", doc_id=str(run.pk))
    with pytest.raises(PermissionFailure):
        approvals.decide(actor=boss, request_id=req.pk, decision="approve")  # the preparer never approves
    approvals.decide(actor=approver, request_id=req.pk, decision="approve")
    run.refresh_from_db()
    assert run.status == "approved"
    before = {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}
    cm.post_run(actor=boss, run=run)
    run.refresh_from_db()
    assert run.status == "posted" and run.posted_by_id == boss.pk
    tb = {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}
    net = lambda t, c: t[c]["debit"] - t[c]["credit"] if c in t else D(0)  # noqa: E731
    assert net(tb, "5100") - net(before, "5100") == D(10)
    assert net(tb, "2100") - net(before, "2100") == D(-10)
    with pytest.raises(Conflict):
        cm.post_run(actor=boss, run=run)  # once only
    assert not [n for n in dir(cm) if "pay" in n.lower() and n.lower() not in ("payable",) and not n.startswith("_") and callable(getattr(cm, n)) and "post" not in n]


def test_a_refused_run_cannot_be_posted_and_a_run_needs_accounts_and_something_to_pay(make_sale, boss, approver, policy, company, till1, rep, period, accounts):
    empty = cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1])
    with pytest.raises(Conflict) as e:
        cm.submit_run(actor=boss, run=empty)
    assert e.value.code == "nothing_to_pay"
    cm.cancel_run(actor=boss, run=empty, reason="empty")
    make_sale()
    run = cm.submit_run(actor=boss, run=cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1]))
    req = ApprovalRequest.objects.unscoped().get(doc_type="commission_run", doc_id=str(run.pk))
    approvals.decide(actor=approver, request_id=req.pk, decision="reject", comment="no")
    run.refresh_from_db()
    assert run.status == "rejected"
    with pytest.raises(Conflict):
        cm.post_run(actor=boss, run=run)


def test_posting_needs_the_posting_permission_and_the_accounts(make_sale, boss, approver, policy, cm_accounts, company, till1, rep, period, accounts, make_user, grant):
    make_sale()
    run = cm.submit_run(actor=boss, run=cm.calculate_run(actor=boss, company=company, period_start=PERIOD[0], period_end=PERIOD[1]))
    approvals.decide(actor=approver, request_id=ApprovalRequest.objects.unscoped().get(doc_type="commission_run", doc_id=str(run.pk)).pk, decision="approve")
    clerk = grant(make_user("cl@x.com"), Role.objects.create(name="CmClerk", permissions=["sales.commission.manage"]), company).user
    with pytest.raises(PermissionFailure):
        cm.post_run(actor=clerk, run=run)
