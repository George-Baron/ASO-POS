"""Doc 31 over HTTP: finder, holds with a second person, reservations, recalls, requisitions."""

import pytest

from apps.inventory.models import ReorderLevel
from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db


@pytest.fixture
def stock(move, v1, loc_a1):
    receive(move, v1, loc_a1, 10, 6)


def test_finder_and_availability_show_reserved_and_held(api_as, boss, company, branch_a, v1, loc_a1, stock):
    a = api_as(boss)
    q = {"company": company.pk, "branch": branch_a.pk}
    assert a.post("/api/v1/inventory/reservations/", {**q, "source_type": "sales_order", "source_id": "SO-1", "lines": [{"variant": v1.pk, "quantity": "3"}]}, format="json").status_code == 201
    r = a.post("/api/v1/inventory/holds/", {**q, "variant": v1.pk, "quantity": "2", "reason_code": "inspection"}, format="json")
    assert r.status_code == 201
    hit = a.get("/api/v1/inventory/finder/", {**q, "q": "I1"}).json()["results"][0]
    assert hit["availability"] == {"on_hand": "10.0000", "reserved": "3.0000", "held": "2.0000", "expired": "0.0000", "available": "5.0000"}
    assert a.get("/api/v1/inventory/availability/", {**q, "variant": v1.pk}).json()["available"] == "5.0000"
    r = a.post("/api/v1/inventory/reservations/", {**q, "source_type": "sales_order", "source_id": "SO-2", "lines": [{"variant": v1.pk, "quantity": "6"}]}, format="json")
    assert r.status_code == 409


def test_releasing_a_hold_over_http_needs_a_reason_and_a_second_person_above_the_limit(api_as, boss, make_user, grant, roles, company, branch_a, v1, stock):
    a = api_as(boss)
    q = {"company": company.pk, "branch": branch_a.pk}
    assert a.put("/api/v1/inventory/hold-limit/", {"company": company.pk, "limit": "10"}, format="json").json()["release_limit"] == "10.0000"
    ref = a.post("/api/v1/inventory/holds/", {**q, "variant": v1.pk, "quantity": "5", "reason_code": "quarantine"}, format="json").json()["hold_ref"]
    assert a.post("/api/v1/inventory/holds/release/", {"company": company.pk, "hold_ref": ref, "reason": ""}, format="json").status_code == 400
    assert a.post("/api/v1/inventory/holds/release/", {"company": company.pk, "hold_ref": ref, "reason": "ok"}, format="json").status_code == 403
    other = grant(make_user("o@x.com"), roles["admin"], company).user
    r = a.post("/api/v1/inventory/holds/release/", {"company": company.pk, "hold_ref": ref, "reason": "ok", "second_person": other.pk}, format="json")
    assert r.status_code == 200 and r.json()["approved_by"] == other.pk
    assert a.get("/api/v1/inventory/holds/", q).json()["results"] == []


def test_requisition_over_http_is_not_a_purchase_order_and_suggestions_drop_once_requested(api_as, boss, company, branch_a, v1, stock):
    ReorderLevel.objects.unscoped().create(company=company, branch=branch_a, variant=v1, min_quantity=15, lead_time_days=0)
    a = api_as(boss)
    q = {"company": company.pk, "branch": branch_a.pk}
    assert a.get("/api/v1/purchasing/replenishment/", q).json()["results"][0]["suggested_quantity"] == "5.0000"
    r = a.post("/api/v1/purchasing/requisitions/", {**q, "client_key": "rq", "from_suggestions": True}, format="json")
    assert r.status_code == 201 and r.json()["lines"] == [{"variant": v1.pk, "quantity": "5.0000"}]
    assert a.get("/api/v1/purchasing/replenishment/", q).json()["results"] == []
    assert a.get("/api/v1/purchasing/orders/", {"company": company.pk}).json().get("count", 0) == 0


def test_recall_over_http_holds_and_traces(api_as, boss, company, branch_a, vbatch, loc_a1, move):
    from apps.catalog.services import catalogue as cat
    b = cat.create_batch(actor=boss, variant=vbatch, batch_number="B1")
    receive(move, vbatch, loc_a1, 6, 2, batch_id=b.pk)
    a = api_as(boss)
    r = a.post("/api/v1/inventory/recalls/", {"company": company.pk, "batches": [b.pk], "reason": "bad lot"}, format="json")
    assert r.status_code == 201 and r.json()["holds"][0]["quantity"] == "6.0000"
    rid = r.json()["id"]
    assert a.get(f"/api/v1/inventory/recalls/{rid}/trace/").json()["moves"][0]["batch"] == "B1"
    assert a.get(f"/api/v1/sales/recalls/{rid}/trace/").json()["by_customer"] == []
    assert a.post(f"/api/v1/inventory/recalls/{rid}/close/", {"note": "x"}, format="json").status_code == 409
