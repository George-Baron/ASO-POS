"""Stock read API: branch scoping (exit criterion), permissions, valuation."""

from decimal import Decimal

import pytest

from apps.inventory.tests.conftest import issue, receive

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def stocked(move, v1, loc_a1, loc_b1, branch_b):
    ma = receive(move, v1, loc_a1, 10, "100")
    mb = receive(move, v1, loc_b1, 7, "50", branch=branch_b)
    return ma, mb


def staff(make_user, roles, grant, company, branch, email, role="stock_poster"):
    return grant(make_user(email), roles[role], company, branch).user


def test_a_branch_restricted_user_sees_only_their_branchs_stock(api_as, stocked, make_user, roles, grant, company, branch_a, branch_b, v1):
    a = api_as(staff(make_user, roles, grant, company, branch_a, "a@x.com"))
    rows = a.get("/api/v1/stock/on-hand/").json()["results"]
    assert [(r["branch"], float(r["quantity"])) for r in rows] == [(branch_a.pk, 10.0)]
    assert rows[0]["sku"] == "I1" and rows[0]["location_code"] == "A1"
    b = api_as(staff(make_user, roles, grant, company, branch_b, "b@x.com"))
    assert [(r["branch"], float(r["quantity"])) for r in b.get("/api/v1/stock/on-hand/").json()["results"]] == [(branch_b.pk, 7.0)]
    # the other branch's moves are hidden too, and fetching one directly is a 404
    ma, mb = stocked
    assert [m["id"] for m in a.get("/api/v1/stock/moves/").json()["results"]] == [ma.pk]
    assert a.get(f"/api/v1/stock/moves/{mb.pk}/").status_code == 404


def test_company_wide_roles_see_every_branch(api_as, stocked, boss):
    rows = api_as(boss).get("/api/v1/stock/on-hand/").json()["results"]
    assert sorted(float(r["quantity"]) for r in rows) == [7.0, 10.0]


def test_filters_and_zero_rows(api_as, boss, move, v1, loc_a1, branch_a):
    receive(move, v1, loc_a1, 3, "10")
    issue(move, v1, loc_a1, 3)
    c = api_as(boss)
    assert c.get("/api/v1/stock/on-hand/").json()["count"] == 0  # nothing on hand: hidden by default
    assert c.get("/api/v1/stock/on-hand/", {"include_zero": "true"}).json()["count"] == 1
    assert c.get("/api/v1/stock/on-hand/", {"branch": branch_a.pk, "include_zero": "true", "variant": v1.pk}).json()["count"] == 1


def test_move_detail_includes_lines_and_cost(api_as, boss, stocked):
    ma, _ = stocked
    body = api_as(boss).get(f"/api/v1/stock/moves/{ma.pk}/").json()
    assert body["reference"] == ma.reference and body["source_type"] == "test"
    (line,) = body["lines"]
    assert (line["sku"], float(line["quantity"]), float(line["cost_amount"])) == ("I1", 10.0, 1000.0)


def test_viewing_stock_needs_the_view_permission(api_as, stocked, make_user, roles, grant, company, branch_a):
    nobody = api_as(make_user("n@x.com"))
    assert nobody.get("/api/v1/stock/on-hand/").status_code == 403
    clerk = api_as(staff(make_user, roles, grant, company, branch_a, "k@x.com", role="catalog_viewer"))
    assert clerk.get("/api/v1/stock/on-hand/").status_code == 403


def test_valuation_is_scoped_and_matches_the_layers(api_as, stocked, make_user, roles, grant, company, branch_a, branch_b, v1, boss):
    a = api_as(staff(make_user, roles, grant, company, branch_a, "a@x.com"))
    r = a.get("/api/v1/stock/valuation/", {"branch": branch_a.pk}).json()
    assert float(r["value"]) == 1000.0
    assert a.get("/api/v1/stock/valuation/", {"branch": branch_b.pk}).status_code in (403, 404)
    assert float(api_as(boss).get("/api/v1/stock/valuation/", {"branch": branch_b.pk, "variant": v1.pk}).json()["value"]) == 350.0


def test_there_is_no_write_api_for_the_ledger(api_as, boss, stocked):
    c = api_as(boss)
    assert c.post("/api/v1/stock/moves/", {}, format="json").status_code in (403, 404, 405)
    assert c.delete(f"/api/v1/stock/moves/{stocked[0].pk}/").status_code in (403, 404, 405)
    assert c.patch("/api/v1/stock/on-hand/1/", {"quantity": 99}, format="json").status_code in (403, 404, 405)
