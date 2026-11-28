# ruff: noqa: F811
"""Pick list API: the full path, and the suggested bins."""

from decimal import Decimal

import pytest

from apps.sales.services import quotes
from apps.sales.tests.conftest import accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def cust_order(boss, company, branch_a, v1):
    return quotes.create_order(actor=boss, company=company, branch=branch_a, client_key="o1", customer_name="Ada Stores", lines=[quotes.DocLineIn(v1.pk, D(5), D(10), D(0))])[0]


def test_the_whole_path_over_the_api(api_as, boss, cust_order, stocked):
    a = api_as(boss)
    r = a.post("/api/v1/sales/pick-lists/", {"client_key": "k1", "order": cust_order.pk}, format="json")
    assert r.status_code == 201
    body = r.json()
    assert body["order_reference"] == cust_order.reference and body["order_kind"] == "customer_order" and body["lines"][0]["bins"][0]["location"] == "A1"
    pid = body["id"]
    assert a.post("/api/v1/sales/pick-lists/", {"client_key": "k1", "order": cust_order.pk}, format="json").status_code == 200
    bad = a.post(f"/api/v1/sales/pick-lists/{pid}/picks/", {"entries": [{"line_no": 1, "picked": "3"}]}, format="json")
    assert bad.status_code == 400
    ok = a.post(f"/api/v1/sales/pick-lists/{pid}/picks/", {"entries": [{"line_no": 1, "picked": "5"}]}, format="json")
    assert ok.status_code == 200 and ok.json()["lines"][0]["picked"] == "5.0000"
    assert a.post(f"/api/v1/sales/pick-lists/{pid}/picked/", {}, format="json").json()["status"] == "picked"
    assert a.post(f"/api/v1/sales/pick-lists/{pid}/pack/", {"packages": "2"}, format="json").json()["packages"] == 2
    done = a.post(f"/api/v1/sales/pick-lists/{pid}/dispatch/", {"carrier": "GIG", "waybill": "W1"}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "dispatched" and done.json()["lines"][0]["bins"] == []


def test_a_viewer_cannot_create_a_pick_list(api_as, make_user, grant, roles, company, cust_order):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    assert api_as(u).post("/api/v1/sales/pick-lists/", {"client_key": "k", "order": cust_order.pk}, format="json").status_code == 403
