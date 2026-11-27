# ruff: noqa: F811
"""Bank reconciliation over HTTP: import, candidates, match, auto-match, book a charge, finish; permissions and scope."""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.services.posting import JLine, post_entry
from apps.accounting.tests.conftest import boss, coa, period  # noqa: F401

D = Decimal
pytestmark = pytest.mark.django_db


def ledger(boss, company, coa, day, amount, key):
    return post_entry(actor=boss, company=company, branch=None, entry_date=day, source_type="t", source_id=key,
                      lines=[JLine(coa["1100"].pk, debit=D(amount)), JLine(coa["4100"].pk, credit=D(amount))]).lines.unscoped().get(account_id=coa["1100"].pk)


def payload(company, coa, **kw):
    d = {"company": company.pk, "account": coa["1100"].pk, "reference": "GTB Nov", "period_start": "2026-11-01", "period_end": "2026-11-30",
         "opening_balance": "0", "closing_balance": "75", "client_key": "s1",
         "lines": [{"txn_date": "2026-11-05", "amount": "100", "description": "Transfer in"}, {"txn_date": "2026-11-28", "amount": "-25", "description": "Charge"}]}
    d.update(kw)
    return d


def test_full_reconciliation_round_trip(api_as, boss, company, coa, period):
    j = ledger(boss, company, coa, date(2026, 11, 5), "100", "a")
    c = api_as(boss)
    r = c.post("/api/v1/accounting/bank-statements/", payload(company, coa), format="json")
    assert r.status_code == 201, r.content
    st = r.json()
    assert st["lines_total"] == 2 and st["lines_matched"] == 0
    assert c.post("/api/v1/accounting/bank-statements/", payload(company, coa), format="json").status_code == 200
    l1, l2 = st["lines"]
    cand = c.get(f"/api/v1/accounting/bank-statements/{st['id']}/candidates/?line={l1['id']}").json()
    assert [x["journal_line"] for x in cand] == [j.pk]
    assert c.post(f"/api/v1/accounting/bank-statements/{st['id']}/finish/").json()["code"] == "lines_unmatched"
    m = c.post(f"/api/v1/accounting/bank-statements/{st['id']}/match/", {"line": l1["id"], "journal_line": j.pk}, format="json")
    assert m.status_code == 200 and m.json()["lines_matched"] == 1
    b = c.post(f"/api/v1/accounting/bank-statements/{st['id']}/book/", {"line": l2["id"], "account": coa["5100"].pk, "memo": "Bank charge"}, format="json")
    assert b.status_code == 200 and b.json()["lines_matched"] == 2
    s = c.get(f"/api/v1/accounting/bank-statements/{st['id']}/summary/").json()
    assert s["difference"] == "0.0000" and s["lines_unmatched"] == 0
    assert c.post(f"/api/v1/accounting/bank-statements/{st['id']}/finish/").json()["status"] == "reconciled"
    assert c.post(f"/api/v1/accounting/bank-statements/{st['id']}/unmatch/", {"line": l1["id"]}, format="json").json()["code"] == "statement_finished"


def test_auto_match_endpoint_and_a_bad_statement(api_as, boss, company, coa, period):
    ledger(boss, company, coa, date(2026, 11, 5), "100", "a")
    c = api_as(boss)
    bad = c.post("/api/v1/accounting/bank-statements/", payload(company, coa, closing_balance="999", client_key="bad"), format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "statement_does_not_add_up"
    st = c.post("/api/v1/accounting/bank-statements/", payload(company, coa), format="json").json()
    r = c.post(f"/api/v1/accounting/bank-statements/{st['id']}/auto-match/", {"days": 3}, format="json").json()
    assert r["matched"] == 1 and r["statement"]["lines_matched"] == 1


def test_permissions_and_company_scope(api_as, make_user, grant, roles, boss, company, other_company, coa, period):
    st = api_as(boss).post("/api/v1/accounting/bank-statements/", payload(company, coa), format="json").json()
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    assert api_as(nobody).get("/api/v1/accounting/bank-statements/").status_code == 403
    assert api_as(nobody).post("/api/v1/accounting/bank-statements/", payload(company, coa, client_key="n"), format="json").status_code == 403
    outsider = make_user()
    grant(outsider, roles["admin"], other_company)
    assert api_as(outsider).get(f"/api/v1/accounting/bank-statements/{st['id']}/").status_code == 404
