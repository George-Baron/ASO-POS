"""Step 9 quality: a failed inspection quarantines stock; the quarantine blocks allocation; a concession needs a second person."""
import pytest

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.inventory.services import allocation, availability, holds
from apps.quality.models import NonConformance
from apps.quality.services import inspections as ins
from apps.quality.services import ncr as ncr_svc
from apps.quality.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
OK = {"Packaging intact": "pass", "Moisture %": "9"}
BAD = {"Packaging intact": "pass", "Moisture %": "14"}


def _open(boss, company, branch_a, plan, v1, qty="20", sid="GRN-1"):
    return ins.open_inspection(actor=boss, company=company, branch=branch_a, plan=plan, variant_id=v1.pk, quantity=qty, source_type="goods_receipt", source_id=sid, supplier_id=7)


def test_a_passing_inspection_holds_nothing(boss, company, branch_a, plan, v1, stock):
    i = ins.record_result(actor=boss, inspection=_open(boss, company, branch_a, plan, v1), results=OK)
    assert i.status == "passed" and i.hold_ref == "" and availability.position(branch_a.pk, v1.pk).held == 0


def test_a_failed_inspection_quarantines_the_stock_and_blocks_allocation(boss, company, branch_a, plan, v1, stock):
    i = ins.record_result(actor=boss, inspection=_open(boss, company, branch_a, plan, v1, qty="50"), results=BAD)
    assert i.status == "failed" and i.hold_ref
    pos = availability.position(branch_a.pk, v1.pk)
    assert pos.held == 50 and pos.available == 0
    with pytest.raises(Conflict):
        allocation.allocate(actor=boss, company=company, branch=branch_a, source_type="sale", source_id="s1", variant_id=v1.pk, quantity="1")
    assert holds.open_holds(company.pk)[0]["reason_code"] == "inspection"
    n = NonConformance.objects.unscoped().get(inspection=i)
    assert n.status == "open" and n.hold_ref == i.hold_ref and n.supplier_id == 7


def test_a_result_is_final_and_every_check_must_be_answered(boss, company, branch_a, plan, v1, stock):
    o = _open(boss, company, branch_a, plan, v1)
    with pytest.raises(ValidationFailure) as e:
        ins.record_result(actor=boss, inspection=o, results={"Packaging intact": "pass"})
    assert e.value.code == "missing_result"
    ins.record_result(actor=boss, inspection=o, results=OK)
    with pytest.raises(Conflict) as e2:
        ins.record_result(actor=boss, inspection=o, results=BAD)
    assert e2.value.code == "already_decided"


def test_opening_twice_for_the_same_source_gives_the_same_inspection(boss, company, branch_a, plan, v1):
    assert _open(boss, company, branch_a, plan, v1).pk == _open(boss, company, branch_a, plan, v1).pk


def test_a_plan_needs_limits_typed_in(boss, company):
    with pytest.raises(ValidationFailure) as e:
        ins.save_plan(actor=boss, company=company, code="x", name="x", criteria=[{"name": "Weight", "kind": "measure"}])
    assert e.value.code == "bad_criteria"


def test_the_inspector_cannot_accept_their_own_failure_as_it_is(boss, company, branch_a, plan, v1, stock, make_user, grant, roles):
    i = ins.record_result(actor=boss, inspection=_open(boss, company, branch_a, plan, v1, qty="10"), results=BAD)
    n = NonConformance.objects.unscoped().get(inspection=i)
    with pytest.raises(PermissionFailure) as e:
        ncr_svc.close_ncr(actor=boss, ncr=n, disposition="use_as_is")
    assert e.value.code == "second_person_required"
    other = make_user("qa2@x.com")
    grant(other, roles["admin"], company)
    ncr_svc.close_ncr(actor=other, ncr=n, disposition="use_as_is", note="customer agreed")
    assert availability.position(branch_a.pk, v1.pk).held == 0


def test_scrap_keeps_the_stock_held_until_it_is_moved(boss, company, branch_a, plan, v1, stock):
    n = NonConformance.objects.unscoped().get(inspection=ins.record_result(actor=boss, inspection=_open(boss, company, branch_a, plan, v1, qty="10"), results=BAD))
    ncr_svc.close_ncr(actor=boss, ncr=n, disposition="scrap")
    assert availability.position(branch_a.pk, v1.pk).held == 10


def test_a_major_ncr_closes_only_after_a_second_person_verifies_the_action(boss, company, branch_a, make_user, grant, roles):
    n = ncr_svc.raise_ncr(actor=boss, company=company, branch=branch_a, description="Seal leaking", severity="major")
    with pytest.raises(Conflict):
        ncr_svc.close_ncr(actor=boss, ncr=n, disposition="rework")
    a = ncr_svc.add_action(actor=boss, ncr=n, description="Change the seal supplier")
    ncr_svc.complete_action(actor=boss, action=a)
    with pytest.raises(PermissionFailure) as e:
        ncr_svc.verify_action(actor=boss, action=a)
    assert e.value.code == "verifier_must_differ"
    other = make_user("v@x.com")
    grant(other, roles["admin"], company)
    ncr_svc.verify_action(actor=other, action=a)
    assert ncr_svc.close_ncr(actor=boss, ncr=n, disposition="rework").status == "closed"


def test_quality_over_the_api(api_as, boss, company, branch_a, plan, v1, stock):
    a = api_as(boss)
    r = a.post("/api/v1/quality/inspections/", {"company": company.pk, "branch": branch_a.pk, "plan": plan.pk, "variant": v1.pk, "quantity": "5", "source_id": "G9"}, format="json")
    assert r.status_code == 201
    done = a.post(f"/api/v1/quality/inspections/{r.json()['id']}/result/", {"results": BAD}, format="json")
    assert done.json()["status"] == "failed" and done.json()["hold_ref"]
    assert a.get(f"/api/v1/quality/ncrs/?company={company.pk}&status=open").json()["results"][0]["hold_ref"] == done.json()["hold_ref"]


def test_a_viewer_cannot_record_results(api_as, make_user, grant, roles, company, branch_a, plan, v1, boss):
    o = _open(boss, company, branch_a, plan, v1)
    u = make_user("viewer@x.com")
    grant(u, roles["viewer"], company)
    assert api_as(u).post(f"/api/v1/quality/inspections/{o.pk}/result/", {"results": OK}, format="json").status_code == 403
    assert api_as(u).get(f"/api/v1/quality/ncrs/?company={company.pk}").status_code == 403
