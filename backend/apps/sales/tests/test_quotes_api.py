# ruff: noqa: F811
"""Quotations and orders over HTTP: the whole path, permissions, and scope."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.sales.tests.conftest import accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db


def body(company, branch, v1, key="k1", **kw):
    d = {"company": company.pk, "branch": branch.pk, "client_key": key, "customer_name": "Ada Stores",
         "valid_until": str(timezone.localdate() + timedelta(days=7)), "lines": [{"variant": v1.pk, "quantity": "2", "unit_price": "100"}]}
    d.update(kw)
    return d


def test_quotation_to_order_end_to_end(api_as, boss, company, branch_a, v1):
    c = api_as(boss)
    r = c.post("/api/v1/sales/quotations/", body(company, branch_a, v1), format="json")
    assert r.status_code == 201, r.content
    q = r.json()
    assert q["status"] == "draft" and q["total"] == "200.0000" and len(q["lines"]) == 1
    assert c.post("/api/v1/sales/quotations/", body(company, branch_a, v1), format="json").status_code == 200  # same key
    assert c.put(f"/api/v1/sales/quotations/{q['id']}/", body(company, branch_a, v1, lines=[{"variant": v1.pk, "quantity": "1", "unit_price": "50"}]), format="json").json()["total"] == "50.0000"
    assert c.post(f"/api/v1/sales/quotations/{q['id']}/send/").json()["status"] == "sent"
    assert c.post(f"/api/v1/sales/quotations/{q['id']}/accept/").json()["status"] == "accepted"
    o = c.post(f"/api/v1/sales/quotations/{q['id']}/convert/", {}, format="json")
    assert o.status_code == 201 and o.json()["quotation_reference"] == q["reference"]
    assert c.post(f"/api/v1/sales/quotations/{q['id']}/convert/", {}, format="json").status_code == 200
    assert c.get(f"/api/v1/sales/quotations/{q['id']}/").json()["order"] == o.json()["id"]
    oid = o.json()["id"]
    assert c.post(f"/api/v1/sales/orders/{oid}/fulfil/", {"note": "Collected"}, format="json").json()["status"] == "fulfilled"
    assert c.post(f"/api/v1/sales/orders/{oid}/cancel/", {"reason": "x"}, format="json").status_code == 409
    assert c.get("/api/v1/sales/orders/?status=fulfilled").json()["results"][0]["id"] == oid


def test_a_direct_order_and_a_clear_refusal(api_as, boss, company, branch_a, v1):
    c = api_as(boss)
    r = c.post("/api/v1/sales/orders/", {k: v for k, v in body(company, branch_a, v1, key="o1").items() if k != "valid_until"}, format="json")
    assert r.status_code == 201 and r.json()["reference"].startswith("SO/")
    bad = c.post("/api/v1/sales/quotations/", body(company, branch_a, v1, key="k9", lines=[]), format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "no_lines"


def test_someone_without_permission_gets_403_and_cannot_see_the_documents(api_as, make_user, grant, roles, boss, company, branch_a, v1):
    q = api_as(boss).post("/api/v1/sales/quotations/", body(company, branch_a, v1), format="json").json()
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    c = api_as(nobody)
    assert c.get("/api/v1/sales/quotations/").status_code == 403
    assert c.post(f"/api/v1/sales/quotations/{q['id']}/send/").status_code == 403
    assert c.post("/api/v1/sales/orders/", body(company, branch_a, v1, key="z"), format="json").status_code == 403


def test_another_companys_user_cannot_reach_a_quotation(api_as, make_user, grant, roles, boss, company, branch_a, other_company, v1):
    q = api_as(boss).post("/api/v1/sales/quotations/", body(company, branch_a, v1), format="json").json()
    outsider = make_user()
    grant(outsider, roles["admin"], other_company)
    assert api_as(outsider).get(f"/api/v1/sales/quotations/{q['id']}/").status_code == 404
