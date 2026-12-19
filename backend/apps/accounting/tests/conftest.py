from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import Account
from apps.accounting.services import chart, periods
from apps.accounting.services.posting import JLine, post_entry
from apps.core.tests.conftest import *  # noqa: F401,F403

D = Decimal

CHART_CSV = """code,name,type,parent_code,postable
1000,Assets,asset,,
1100,Cash,asset,1000,
1200,Inventory,asset,1000,
2000,Liabilities,liability,,
2100,VAT payable,liability,2000,
3000,Equity,equity,,
4000,Income,income,,
4100,Sales,income,4000,
5000,Expenses,expense,,
5100,Cost of sales,expense,5000,
"""


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("acct@x.com"), roles["admin"], company).user


@pytest.fixture
def coa(company, boss):
    chart.import_chart(actor=boss, company=company, csv_text=CHART_CSV)
    return {a.code: a for a in Account.objects.unscoped().filter(company=company)}


@pytest.fixture
def period(company, boss):
    return periods.create_period(actor=boss, company=company, name="2026-11", start=date(2026, 11, 1), end=date(2026, 11, 30))


_n = {"i": 0}


def sid():
    _n["i"] += 1
    return f"J-{_n['i']}"


@pytest.fixture
def post(boss, company, branch_a):
    def _post(lines, *, entry_date=date(2026, 11, 15), branch=branch_a, actor=boss, source_type="test", source_id=None, **kw):
        return post_entry(actor=actor, company=company, branch=branch, entry_date=entry_date, source_type=source_type,
                          source_id=source_id or sid(), lines=lines, **kw)
    return _post


def dr(acct, amount, **kw):
    return JLine(account_id=acct.pk, debit=D(amount), credit=D(0), **kw)


def cr(acct, amount, **kw):
    return JLine(account_id=acct.pk, debit=D(0), credit=D(amount), **kw)


@pytest.fixture
def approver(make_user, roles, grant, company):
    return grant(make_user("approver@x.com"), roles["approver1"], company).user


@pytest.fixture
def reopen_ok(boss, approver, company, roles):
    """Approved reopen request for a period: a request, a policy, and a different person approving it."""
    from apps.core.models import ApprovalRequest
    from apps.core.services import approvals
    approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "period_reopen", "name": "reopen"},
                          steps=[{"order": 1, "name": "Finance", "approver_role": roles["approver1"]}])

    def go(period, reason="correction"):
        r = periods.request_reopen(actor=boss, period=period, reason=reason)
        req = ApprovalRequest.objects.unscoped().get(doc_type="period_reopen", doc_id=str(r.pk))
        approvals.decide(actor=approver, request_id=req.pk, decision="approve")
        return r
    return go
