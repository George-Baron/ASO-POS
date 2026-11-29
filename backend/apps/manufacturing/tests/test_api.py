"""Manufacturing API."""

import pytest

from apps.manufacturing.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
U = "/api/v1/manufacturing/"


def test_recipes_over_the_api(api_as, boss, company, finished, v1, v2):
    a = api_as(boss)
    body = {"company": company.pk, "code": "api1", "name": "API recipe", "output_variant": finished.pk, "output_quantity": "10",
            "components": [{"variant": v1.pk, "quantity": "20"}, {"variant": v2.pk, "quantity": "5", "scrap_percent": "10"}]}
    r = a.post(U + "boms/", body, format="json")
    assert r.status_code == 201 and r.json()["code"] == "API1" and len(r.json()["components"]) == 2
    assert a.post(U + "boms/", body, format="json").status_code == 409
    up = a.patch(U + f"boms/{r.json()['id']}/", {"requires_quality_check": True, "components": [{"variant": v1.pk, "quantity": "3"}]}, format="json")
    assert up.status_code == 200 and up.json()["requires_quality_check"] and [c["quantity"] for c in up.json()["components"]] == ["3.0000"]
    assert [b["code"] for b in a.get(U + "boms/").json()["results"]] == ["API1"]


def test_the_whole_production_path_over_the_api(api_as, boss, company, branch_a, bom, loc_a1, loc_a2, mfg_accounts, stocked, v1, v2, finished):
    a = api_as(boss)
    body = {"company": company.pk, "branch": branch_a.pk, "bom": bom.pk, "planned_quantity": "20", "source_location": loc_a1.pk, "output_location": loc_a2.pk, "client_key": "w1"}
    first, again = a.post(U + "orders/", body, format="json"), a.post(U + "orders/", body, format="json")
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["status"] == "draft"
    oid = first.json()["id"]
    assert a.post(U + f"orders/{oid}/release/").json()["status"] == "released"
    iss = {"client_key": "i1", "lines": [{"variant": v1.pk, "quantity": "40"}, {"variant": v2.pk, "quantity": "10"}]}
    r1, r2 = a.post(U + f"orders/{oid}/issue/", iss, format="json"), a.post(U + f"orders/{oid}/issue/", iss, format="json")
    assert (r1.status_code, r2.status_code) == (201, 200) and r1.json()["materials_cost"] == "270.0000" and len(r1.json()["issues"]) == 1
    chk = a.post(U + f"orders/{oid}/check/", {"checked_quantity": "20", "rejected_quantity": "0", "passed": True}, format="json")
    assert chk.status_code == 201 and len(chk.json()["checks"]) == 1
    done = a.post(U + f"orders/{oid}/complete/", {"good_quantity": "20", "conversion_cost": "30"}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "completed" and done.json()["unit_cost"] == "15.0000"
    rev = a.post(U + f"orders/{oid}/reverse-completion/", {"reason": "miscount"}, format="json")
    assert rev.status_code == 200 and rev.json()["status"] == "in_progress" and rev.json()["unit_cost"] is None
    back = a.post(U + f"orders/{oid}/reverse-issue/", {"issue": r1.json()["issues"][0]["id"], "reason": "return"}, format="json")
    assert back.status_code == 200 and back.json()["status"] == "released" and back.json()["issues"][0]["reversed"] is True
    assert a.post(U + f"orders/{oid}/cancel/", {"reason": "done with it"}, format="json").json()["status"] == "cancelled"
    assert a.get(U + "orders/?status=cancelled").json()["results"][0]["id"] == oid


def test_errors_come_back_with_codes(api_as, boss, order, v1):
    a = api_as(boss)
    r = a.post(U + f"orders/{order.pk}/issue/", {"client_key": "x", "lines": [{"variant": v1.pk, "quantity": "999"}]}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "over_issue"


def test_accounts_setup_over_the_api(api_as, boss, company, coa, period):
    a = api_as(boss)
    r = a.put(U + "accounts/", {"company": company.pk, "inventory": coa["1200"].pk, "wip": coa["1100"].pk, "conversion": coa["5100"].pk}, format="json")
    assert r.status_code == 200 and a.get(U + f"accounts/?company={company.pk}").json()["wip"] == coa["1100"].pk


def test_a_viewer_cannot_manage_production(api_as, make_user, grant, roles, company, branch_a, bom, loc_a1, loc_a2):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    r = api_as(u).post(U + "orders/", {"company": company.pk, "branch": branch_a.pk, "bom": bom.pk, "planned_quantity": "1", "source_location": loc_a1.pk,
                                       "output_location": loc_a2.pk, "client_key": "v"}, format="json")
    assert r.status_code == 403
