# ruff: noqa: F811
"""Step 7 staff endpoints: allowed and refused."""

import pytest

from apps.core.models import Role
from apps.customers.services import customers as cust_svc
from apps.sales.tests.conftest import accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db
U = "/api/v1/sales/"


@pytest.fixture
def nobody(make_user, grant, company):
    return grant(make_user("nobody7@x.com"), Role.objects.create(name="Nobody7", permissions=["core.company.view"]), company).user


def test_credit_terms_hold_and_release_over_the_api(api_as, boss, nobody, company):
    c = api_as(boss)
    r = c.post(U + "credit-terms/", {"company": company.pk, "customer": 5, "credit_limit": "1000", "terms_days": 30}, format="json")
    assert r.status_code == 200 and r.json()["credit_limit"] == "1000.0000" and r.json()["exposure"] == "0.0000"
    assert c.post(U + "credit-terms/hold/", {"company": company.pk, "customer": 5, "reason": "Late"}, format="json").json()["on_hold"] is True
    assert c.post(U + "credit-terms/release/", {"company": company.pk, "customer": 5}, format="json").json()["on_hold"] is False
    assert c.post(U + "credit-terms/nonsense/", {"company": company.pk, "customer": 5}, format="json").status_code == 404
    d = api_as(nobody)
    assert d.post(U + "credit-terms/", {"company": company.pk, "customer": 5, "credit_limit": "1", "terms_days": 1}, format="json").status_code == 403
    assert d.get(U + f"credit-terms/?company={company.pk}").status_code == 403


def test_delivery_zones_over_the_api(api_as, boss, nobody, company):
    c = api_as(boss)
    z = c.post(U + "delivery-zones/", {"company": company.pk, "name": "Island", "fee": "1500", "areas": "Ikoyi"}, format="json")
    assert z.status_code == 201
    zid = z.json()["id"]
    u = c.put(U + f"delivery-zones/{zid}/", {"company": company.pk, "name": "Island", "fee": "2000", "is_active": False}, format="json")
    assert u.json()["fee"] == "2000.0000" and u.json()["is_active"] is False
    assert [x["name"] for x in c.get(U + f"delivery-zones/?company={company.pk}").json()["results"]] == ["Island"]
    assert api_as(nobody).post(U + "delivery-zones/", {"company": company.pk, "name": "X", "fee": "1"}, format="json").status_code == 403
    assert c.post(U + "delivery-zones/", {"company": company.pk, "name": "Bad", "fee": "-5"}, format="json").status_code == 400


def test_reps_and_commission_run_over_the_api(api_as, boss, nobody, company, coa):
    c = api_as(boss)
    assert c.post(U + "reps/", {"company": company.pk, "user": boss.pk, "rate_percent": "4"}, format="json").status_code == 200
    assert c.post(U + "reps/", {"company": company.pk, "user": boss.pk, "rate_percent": "400"}, format="json").status_code == 400
    assert c.get(U + f"reps/?company={company.pk}").json()["results"][0]["rate_percent"] == "4.0000"
    assert c.post(U + "commission-accounts/", {"company": company.pk, "expense": coa["5100"].pk, "payable": coa["2100"].pk}, format="json").status_code == 200
    assert c.post(U + "commission-accounts/", {"company": company.pk, "expense": coa["4100"].pk, "payable": coa["2100"].pk}, format="json").status_code == 400
    run = c.post(U + "commission-runs/", {"company": company.pk, "period_start": "2026-11-01", "period_end": "2026-11-30"}, format="json")
    assert run.status_code == 201 and run.json()["total"] == "0.0000"
    assert c.post(U + f"commission-runs/{run.json()['id']}/post/", {}, format="json").status_code == 409  # not approved
    assert c.post(U + f"commission-runs/{run.json()['id']}/cancel/", {"reason": "empty"}, format="json").json()["status"] == "cancelled"
    d = api_as(nobody)
    assert d.post(U + "reps/", {"company": company.pk, "user": boss.pk, "rate_percent": "1"}, format="json").status_code == 403
    assert d.get(U + f"commission-runs/?company={company.pk}").status_code == 403


def test_crm_over_the_api(api_as, boss, nobody, company, branch_a, v1, stocked):
    c = api_as(boss)
    lead = c.post(U + "leads/", {"company": company.pk, "name": "Ada", "phone": "0803 000 0001"}, format="json")
    assert lead.status_code == 201
    dup = c.post(U + "leads/", {"company": company.pk, "name": "Ada 2", "phone": "08030000001"}, format="json")
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate_warning"
    assert c.post(U + "leads/", {"company": company.pk, "name": "Ada 2", "phone": "08030000001", "confirm_duplicate": True}, format="json").status_code == 201
    lid = lead.json()["id"]
    assert c.post(U + f"leads/{lid}/lose/", {"reason": ""}, format="json").status_code == 400
    conv = c.post(U + f"leads/{lid}/convert/", {"title": "Fit-out", "expected_value": "1000"}, format="json")
    assert conv.status_code == 200
    oid = conv.json()["opportunity"]["id"]
    assert c.post(U + f"opportunities/{oid}/quotation/", {"branch": branch_a.pk, "valid_until": "2026-12-31", "lines": [{"variant": v1.pk, "quantity": "1"}]}, format="json").status_code == 409
    assert c.post(U + f"opportunities/{oid}/win/", {}, format="json").json()["status"] == "won"
    q = c.post(U + f"opportunities/{oid}/quotation/", {"branch": branch_a.pk, "valid_until": "2026-12-31", "lines": [{"variant": v1.pk, "quantity": "1", "unit_price": "100"}]}, format="json")
    assert q.status_code == 201 and q.json()["reference"].startswith("QUO")
    assert len(c.get(U + f"opportunities/?company={company.pk}").json()["results"]) == 1
    d = api_as(nobody)
    assert d.post(U + "leads/", {"company": company.pk, "name": "X", "phone": "0801234"}, format="json").status_code == 403
    assert d.post(U + f"leads/{lid}/lose/", {"reason": "x"}, format="json").status_code in (403, 404)
    cust_svc  # noqa: B018
