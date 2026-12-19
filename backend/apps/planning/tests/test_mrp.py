"""Step 9 planning: an MRP shortage creates a requisition suggestion, never a purchase order."""
import pytest

from apps.manufacturing.services import production
from apps.manufacturing.tests.conftest import *  # noqa: F401,F403
from apps.planning.models import MrpLine
from apps.planning.services import mrp
from apps.purchasing.models import PurchaseOrder, Requisition, RequisitionLine

pytestmark = pytest.mark.django_db


@pytest.fixture
def big_order(boss, company, branch_a, bom, loc_a1, loc_a2, mfg_accounts, stocked):
    # 200 finished units need 400 of v1 (100 on hand) and 110 of v2 (50 on hand)
    o, _ = production.create_order(actor=boss, company=company, branch=branch_a, bom=bom, planned_quantity="200", source_location=loc_a1, output_location=loc_a2, client_key="big")
    return production.release_order(actor=boss, order=o)


def test_a_shortage_becomes_a_requisition_not_a_purchase_order(boss, company, branch_a, big_order, v1, v2):
    run, created = mrp.run_mrp(actor=boss, company=company, branch=branch_a, client_key="r1")
    assert created and run.requisition_id
    lines = {x.variant_id: x.shortage for x in MrpLine.objects.unscoped().filter(run=run)}
    assert lines == {v1.pk: 300, v2.pk: 60}
    req = Requisition.objects.unscoped().get(pk=run.requisition_id)
    assert req.source == "mrp" and req.status == "open"
    assert {x.variant_id: x.quantity for x in RequisitionLine.objects.unscoped().filter(requisition=req)} == {v1.pk: 300, v2.pk: 60}
    assert PurchaseOrder.objects.unscoped().count() == 0


def test_running_again_does_not_ask_for_the_same_need_twice(boss, company, branch_a, big_order):
    first, _ = mrp.run_mrp(actor=boss, company=company, branch=branch_a, client_key="r1")
    same, created = mrp.run_mrp(actor=boss, company=company, branch=branch_a, client_key="r1")
    assert same.pk == first.pk and not created
    second, _ = mrp.run_mrp(actor=boss, company=company, branch=branch_a, client_key="r2")
    assert second.requisition_id is None  # the open requisition already covers it
    assert Requisition.objects.unscoped().count() == 1


def test_no_shortage_makes_no_requisition(boss, company, branch_a, order):
    run, _ = mrp.run_mrp(actor=boss, company=company, branch=branch_a, client_key="ok")
    assert run.requisition_id is None


def test_mrp_over_the_api_needs_the_permission(api_as, boss, company, branch_a, big_order, make_user, grant, roles):
    a = api_as(boss)
    r = a.post("/api/v1/planning/mrp/", {"company": company.pk, "branch": branch_a.pk, "client_key": "api1"}, format="json")
    assert r.status_code == 201 and len(r.json()["lines"]) == 2 and r.json()["requisition"]
    v = make_user("v@x.com")
    grant(v, roles["viewer"], company)
    assert api_as(v).post("/api/v1/planning/mrp/", {"company": company.pk, "branch": branch_a.pk, "client_key": "x"}, format="json").status_code == 403
