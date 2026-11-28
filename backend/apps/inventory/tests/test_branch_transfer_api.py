"""Branch transfer API: both ends see it, the receiver can receive without access to the sending branch."""

import pytest

from apps.core.models import Role, StockLocation
from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup_(move, v1, loc_a1, company, branch_b, wh_b):
    receive(move, v1, loc_a1, 10, 6)
    return StockLocation.objects.unscoped().create(company=company, branch=branch_b, warehouse=wh_b, code="TRANSIT", name="Transit", kind="transit")


def test_ship_receive_and_visibility_over_the_api(api_as, boss, make_user, grant, company, branch_a, branch_b, v1, loc_a1, loc_b1, setup_):
    transit = setup_
    a = api_as(boss)
    body = {"company": company.pk, "from_branch": branch_a.pk, "to_branch": branch_b.pk, "transit_location": transit.pk, "client_key": "k1",
            "lines": [{"variant": v1.pk, "from_location": loc_a1.pk, "quantity": "4"}]}
    first, again = a.post("/api/v1/inventory/branch-transfers/", body, format="json"), a.post("/api/v1/inventory/branch-transfers/", body, format="json")
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    assert first.json()["status"] == "in_transit" and first.json()["to_branch_name"] == branch_b.name and first.json()["lines"][0]["received"] == "0.0000"
    tid = first.json()["id"]

    role = Role.objects.create(name="Receiver", permissions=["inventory.branchtransfer.receive", "inventory.branchtransfer.view", "inventory.stock.post"])
    receiver = make_user("r@x.com")
    grant(receiver, role, company, branch_b)  # sees only branch B
    b = api_as(receiver)
    assert [x["id"] for x in b.get("/api/v1/inventory/branch-transfers/").json()["results"]] == [tid]  # inbound is visible to the receiving branch
    r = b.post(f"/api/v1/inventory/branch-transfers/{tid}/receive/", {"client_key": "r1", "entries": [{"line_no": 1, "quantity": "4", "location": loc_b1.pk}]}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "received"


def test_a_user_of_an_unrelated_branch_does_not_see_it_and_cannot_ship(api_as, boss, make_user, grant, company, branch_a, branch_b, v1, loc_a1, setup_):
    api_as(boss).post("/api/v1/inventory/branch-transfers/", {"company": company.pk, "from_branch": branch_a.pk, "to_branch": branch_b.pk, "transit_location": setup_.pk,
                      "client_key": "k1", "lines": [{"variant": v1.pk, "from_location": loc_a1.pk, "quantity": "1"}]}, format="json")
    role = Role.objects.create(name="Viewer2", permissions=["inventory.branchtransfer.view", "inventory.branchtransfer.ship"])
    u = make_user("v@x.com")
    from apps.core.models import Branch
    other = Branch.objects.unscoped().create(company=company, code="C", name="C")
    grant(u, role, company, other)
    c = api_as(u)
    assert c.get("/api/v1/inventory/branch-transfers/").json()["results"] == []
    assert c.post("/api/v1/inventory/branch-transfers/", {"company": company.pk, "from_branch": branch_a.pk, "to_branch": branch_b.pk, "transit_location": setup_.pk,
                  "client_key": "k2", "lines": [{"variant": v1.pk, "from_location": loc_a1.pk, "quantity": "1"}]}, format="json").status_code == 400  # branch A is outside their scope
