# ruff: noqa: F811
"""Receivables over HTTP: order -> invoice -> part receipts -> ageing -> reversal, and the receivable account setting."""

from datetime import date

import pytest

from apps.accounting.models import Account
from apps.sales.services import quotes as qsvc
from apps.sales.tests.conftest import D, accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def order(boss, company, branch_a, v1, period):
    return qsvc.create_order(actor=boss, company=company, branch=branch_a, client_key="o", customer_name="Ada", lines=[qsvc.DocLineIn(v1.pk, D(2), D(100))])[0]


def test_set_the_receivable_account_then_invoice_receive_and_age(api_as, boss, company, coa, accounts, order):
    c = api_as(boss)
    got = c.get(f"/api/v1/sales/receivable-account/?company={company.pk}").json()
    assert got["account"] is None and len(got["options"]) >= 2
    ar = Account.objects.unscoped().create(company=company, code="1150", name="Receivables", type="asset", parent=coa["1000"], is_postable=True)
    assert c.put("/api/v1/sales/receivable-account/", {"company": company.pk, "account": ar.pk}, format="json").json()["account"]["code"] == "1150"
    today = date.today()
    r = c.post("/api/v1/sales/invoices/", {"order": order.pk, "invoice_date": "2026-11-01", "terms_days": 10, "client_key": "i1"}, format="json")
    assert r.status_code == 201, r.content
    inv = r.json()
    assert inv["status"] == "unpaid" and inv["total"] == "200.0000" and inv["order_reference"].startswith("SO/")
    assert c.post("/api/v1/sales/invoices/", {"order": order.pk, "invoice_date": "2026-11-02", "terms_days": 10, "client_key": "i2"}, format="json").json()["code"] == "already_invoiced"
    ag = c.get("/api/v1/sales/invoices/aging/?as_of=2026-12-31").json()
    assert ag["total"] == "200.0000" and ag["buckets"]["31_60"] == "200.0000"  # due 11 Nov, 50 days late on 31 Dec
    rc = c.post("/api/v1/sales/customer-receipts/", {"invoice": inv["id"], "deposited_to": coa["1100"].pk, "amount": "80", "received_at": str(today), "client_key": "r1"}, format="json")
    assert rc.status_code == 201 and rc.json()["reference"].startswith("RCT/")
    assert c.get(f"/api/v1/sales/invoices/{inv['id']}/").json()["status"] == "part_paid"
    assert c.get("/api/v1/sales/invoices/aging/?as_of=2026-12-31").json()["total"] == "120.0000"
    assert c.post(f"/api/v1/sales/invoices/{inv['id']}/reverse/", {"reason": "x"}, format="json").json()["code"] == "has_receipts"
    assert c.post(f"/api/v1/sales/customer-receipts/{rc.json()['id']}/reverse/", {"reason": "Bounced"}, format="json").json()["reversed"] is True
    assert c.post(f"/api/v1/sales/invoices/{inv['id']}/reverse/", {"reason": "Wrong"}, format="json").json()["status"] == "reversed"


def test_permissions_and_scope(api_as, make_user, grant, roles, boss, company, other_company, coa, accounts, order):
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    c = api_as(nobody)
    assert c.get("/api/v1/sales/invoices/").status_code == 403
    assert c.get(f"/api/v1/sales/receivable-account/?company={company.pk}").status_code == 403
    outsider = make_user()
    grant(outsider, roles["admin"], other_company)
    assert api_as(outsider).get("/api/v1/sales/invoices/").json()["results"] == []
