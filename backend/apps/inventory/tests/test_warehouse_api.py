"""Warehouse operations API: blind counts hide the expected quantities; transfers replay by key."""

import pytest

from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db


@pytest.fixture
def stock(move, v1, loc_a1):
    receive(move, v1, loc_a1, 10, 6)


def test_a_blind_count_never_sends_the_expected_quantity_until_it_is_closed(api_as, boss, company, branch_a, v1, loc_a1, stock):
    a = api_as(boss)
    r = a.post("/api/v1/inventory/counts/", {"company": company.pk, "branch": branch_a.pk, "location": loc_a1.pk, "client_key": "c1"}, format="json")
    assert r.status_code == 201
    row = r.json()["lines"][0]
    assert "expected" not in row and "variance" not in row and row["sku"] == "I1"
    cid = r.json()["id"]
    assert "expected" not in a.get(f"/api/v1/inventory/counts/{cid}/").json()["lines"][0]
    r = a.post(f"/api/v1/inventory/counts/{cid}/counts/", {"entries": [{"variant": v1.pk, "counted": "10"}]}, format="json")
    assert r.status_code == 200 and r.json()["lines"][0]["counted"] == "10.0000"
    r = a.post(f"/api/v1/inventory/counts/{cid}/finish/", {}, format="json")
    assert r.json()["status"] == "closed" and r.json()["lines"][0]["expected"] == "10.0000" and r.json()["lines"][0]["variance"] == "0.0000"


def test_a_count_that_is_not_blind_shows_expected_and_a_repeat_open_replays(api_as, boss, company, branch_a, loc_a1, stock):
    a = api_as(boss)
    body = {"company": company.pk, "branch": branch_a.pk, "location": loc_a1.pk, "client_key": "c2", "blind": False}
    first, again = a.post("/api/v1/inventory/counts/", body, format="json"), a.post("/api/v1/inventory/counts/", body, format="json")
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    assert first.json()["lines"][0]["expected"] == "10.0000"


def test_transfer_over_the_api_replays_and_reverses(api_as, boss, company, branch_a, v1, loc_a1, loc_a2, stock):
    a = api_as(boss)
    body = {"company": company.pk, "branch": branch_a.pk, "client_key": "t1", "reason_code": "putaway",
            "lines": [{"variant": v1.pk, "from_location": loc_a1.pk, "to_location": loc_a2.pk, "quantity": "3"}]}
    first, again = a.post("/api/v1/inventory/transfers/", body, format="json"), a.post("/api/v1/inventory/transfers/", body, format="json")
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    assert first.json()["lines"][0]["to_code"] == "A2"
    r = a.post(f"/api/v1/inventory/transfers/{first.json()['id']}/reverse/", {"reason": "oops"}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "reversed"
    bad = a.post("/api/v1/inventory/transfers/", {**body, "client_key": "t2", "lines": [{**body["lines"][0], "quantity": "99"}]}, format="json")
    assert bad.status_code == 409 and bad.json()["code"] == "insufficient_stock"


def test_a_viewer_cannot_open_a_count(api_as, make_user, grant, roles, company, branch_a, loc_a1, stock):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    r = api_as(u).post("/api/v1/inventory/counts/", {"company": company.pk, "branch": branch_a.pk, "location": loc_a1.pk, "client_key": "c3"}, format="json")
    assert r.status_code == 403
