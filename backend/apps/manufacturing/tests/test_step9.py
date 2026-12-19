"""Step 9 manufacturing: recipe versions, work centres and routes, and the stock ledger agreeing with its projection after a production run."""
from decimal import Decimal

import pytest

from apps.core.exceptions import Conflict, PermissionFailure
from apps.inventory.models import StockQuant
from apps.inventory.services.ledger import verify_projection
from apps.manufacturing.services import boms, production, routing
from apps.manufacturing.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
D = Decimal


def test_a_revision_is_a_new_version_and_old_orders_keep_theirs(boss, company, bom, order, v1):
    new = boms.revise_bom(actor=boss, bom=bom, components=[boms.ComponentIn(v1.pk, "25")], name="Finished recipe v2")
    bom.refresh_from_db()
    assert (new.version, new.code, bom.is_active, new.is_active) == (2, bom.code, False, True)
    order.refresh_from_db()
    assert order.bom_id == bom.pk  # the order made from version 1 is untouched
    with pytest.raises(Conflict) as e:
        boms.revise_bom(actor=boss, bom=bom)  # version 1 is no longer current
    assert e.value.code == "not_current_version"
    with pytest.raises(Conflict):
        boms.create_bom(actor=boss, company=company, code=bom.code, name="dup", output_variant_id=bom.output_variant_id, output_quantity="1", components=[boms.ComponentIn(v1.pk, "1")])


def test_a_route_costs_labour_and_machine_time_at_the_rates_the_company_typed(boss, company, bom):
    wc = routing.save_work_centre(actor=boss, company=company, code="mix", name="Mixing", hourly_rate="600")
    pk = routing.save_work_centre(actor=boss, company=company, code="pack", name="Packing", hourly_rate="300")
    routing.set_route(actor=boss, bom=bom, steps=[routing.StepIn("Mix", wc.pk, "30", "2"), routing.StepIn("Pack", pk.pk, "0", "1")])
    c = routing.planned_conversion_cost(bom, "20")
    # mix: 30 + 2x20 = 70 min at 600/h = 700; pack: 20 min at 300/h = 100
    assert c["conversion_cost"] == "800.0000" and [s["cost"] for s in c["steps"]] == ["700.0000", "100.0000"]
    new = boms.revise_bom(actor=boss, bom=bom)
    assert len(routing.RouteStep.objects.unscoped().filter(bom=new)) == 2  # the route travels with the new version


def test_a_route_needs_active_work_centres_and_the_permission(boss, company, bom, make_user, grant, roles):
    with pytest.raises(Exception) as e:  # noqa: B017 - ValidationFailure; asserted by code below
        routing.set_route(actor=boss, bom=bom, steps=[routing.StepIn("Mix", 999999)])
    assert getattr(e.value, "code", "") == "bad_step"
    v = make_user("v@x.com")
    grant(v, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        routing.save_work_centre(actor=v, company=company, code="x", name="x", hourly_rate="1")


def test_a_production_run_consumes_materials_and_receives_output_and_the_ledger_agrees_with_the_projection(boss, order, v1, v2, finished, loc_a1, loc_a2):
    production.issue_materials(actor=boss, order=order, client_key="i1", lines=[production.IssueIn(v1.pk, "40"), production.IssueIn(v2.pk, "10")])
    production.complete_order(actor=boss, order=order, good_quantity="20", conversion_cost="30")

    def on_hand(v, loc):
        return sum((q.quantity for q in StockQuant.objects.unscoped().filter(variant=v, location=loc)), D(0))

    assert on_hand(v1, loc_a1) == 60 and on_hand(v2, loc_a1) == 40 and on_hand(finished, loc_a2) == 20
    assert verify_projection() == []


def test_work_centres_and_versions_over_the_api(api_as, boss, company, bom, v1):
    a = api_as(boss)
    wc = a.post("/api/v1/manufacturing/work-centres/", {"company": company.pk, "code": "oven", "name": "Oven", "hourly_rate": "900"}, format="json")
    assert wc.status_code == 201 and wc.json()["code"] == "OVEN"
    r = a.put(f"/api/v1/manufacturing/boms/{bom.pk}/route/", {"steps": [{"name": "Bake", "work_centre": wc.json()["id"], "run_minutes_per_unit": "3"}]}, format="json")
    assert r.status_code == 200
    assert a.get(f"/api/v1/manufacturing/boms/{bom.pk}/costing/?quantity=10").json()["conversion_cost"] == "450.0000"
    rev = a.post(f"/api/v1/manufacturing/boms/{bom.pk}/revise/", {"output_quantity": "12"}, format="json")
    assert rev.status_code == 201 and rev.json()["version"] == 2
    assert a.get(f"/api/v1/manufacturing/boms/{bom.pk}/").json()["is_active"] is False
