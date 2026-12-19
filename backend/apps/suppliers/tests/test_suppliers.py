"""Step 9 suppliers: onboarding by two people, documents, contracts, and scorecards computed from receipts and inspections."""
from datetime import date

import pytest

from apps.core.exceptions import Conflict, PermissionFailure
from apps.purchasing.models import GoodsReceipt
from apps.purchasing.tests.conftest import *  # noqa: F401,F403
from apps.purchasing.tests.test_receiving import RL, grn
from apps.quality.services import inspections as qins
from apps.suppliers.selectors import scorecard as sc
from apps.suppliers.services import onboarding as svc

pytestmark = pytest.mark.django_db
D = Decimal = __import__("decimal").Decimal


@pytest.fixture
def second(make_user, roles, grant, company):
    return grant(make_user("second@x.com"), roles["admin"], company).user


def test_onboarding_needs_documents_and_a_second_person(boss, second, company, supplier):
    p = svc.start_profile(actor=boss, company=company, supplier=supplier, tax_id="TIN-1")
    with pytest.raises(Conflict) as e:
        svc.submit(actor=boss, profile=p)
    assert e.value.code == "documents_required"
    svc.add_document(actor=boss, profile=p, doc_type="Registration certificate", number="RC123", expires_on=date(2027, 1, 1))
    svc.add_contract(actor=boss, profile=p, reference="C-1", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), terms="Net 30")
    svc.submit(actor=boss, profile=p)
    with pytest.raises(PermissionFailure) as e2:
        svc.approve(actor=boss, profile=p)
    assert e2.value.code == "approver_must_differ"
    assert svc.approve(actor=second, profile=p).status == "approved"
    assert svc.suspend(actor=second, profile=p, reason="Late deliveries").status == "suspended"


def test_scorecard_with_an_approved_order(boss, company, branch_a, po, supplier, loc_a1, v1, v2, accounts, period):
    # the fixture order expects nothing by date; give it a due date after the receipt (11-15) so the receipt is on time
    from apps.purchasing.models import PurchaseOrder
    PurchaseOrder.objects.unscoped().filter(pk=po.pk).update(expected_date=date(2026, 11, 20))
    grn(boss, po, loc_a1, [RL(v1, 10), RL(v2, 2)])  # 12 of 15 received
    plan = qins.save_plan(actor=boss, company=company, code="in1", name="Incoming", criteria=[{"name": "Packaging", "kind": "pass_fail"}])
    receipt = GoodsReceipt.objects.unscoped().get(purchase_order=po)
    rows = svc.inspect_receipt(actor=boss, receipt_id=receipt.pk, plan=plan)
    assert len(rows) == 2 and [r.pk for r in svc.inspect_receipt(actor=boss, receipt_id=receipt.pk, plan=plan)] == [r.pk for r in rows]
    qins.record_result(actor=boss, inspection=rows[0], results={"Packaging": "pass"})
    qins.record_result(actor=boss, inspection=rows[1], results={"Packaging": "fail"})
    s = sc.scorecard(company.pk, supplier.pk)
    assert (s["on_time_rate"], s["fill_rate"], s["quality_pass_rate"]) == ("100.00", "80.00", "50.00")
    assert s["overall"] == "76.67"


def test_a_supplier_with_no_history_has_no_scores(company, supplier, boss):
    s = sc.scorecard(company.pk, supplier.pk)
    assert s["overall"] is None and s["on_time_rate"] is None and s["quality_pass_rate"] is None


def test_expiring_documents_and_the_api(api_as, boss, second, company, supplier):
    a = api_as(boss)
    r = a.post("/api/v1/suppliers/profiles/", {"company": company.pk, "supplier": supplier.pk}, format="json")
    assert r.status_code == 201
    pid = r.json()["id"]
    a.post(f"/api/v1/suppliers/profiles/{pid}/documents/", {"doc_type": "Licence", "expires_on": "2026-11-25"}, format="json")
    assert a.post(f"/api/v1/suppliers/profiles/{pid}/submit/").json()["status"] == "submitted"
    assert a.post(f"/api/v1/suppliers/profiles/{pid}/approve/").status_code == 403
    assert api_as(second).post(f"/api/v1/suppliers/profiles/{pid}/approve/").json()["status"] == "approved"
    got = a.get(f"/api/v1/suppliers/expiring-documents/?company={company.pk}&days=3650").json()["results"]
    assert got[0]["doc_type"] == "Licence"
    assert a.get(f"/api/v1/suppliers/scorecard/{supplier.pk}/?company={company.pk}").status_code == 200
