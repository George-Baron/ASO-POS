"""Stock adjustments (doc 16 step 6): approval before any stock change; one move + one balanced journal on posting."""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import JournalEntry, JournalLine
from apps.accounting.tests.conftest import coa, period  # noqa: F401
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import Role, StatusHistory
from apps.core.services import approvals
from apps.inventory.models import StockAdjustment, StockMove, StockQuant
from apps.inventory.services import adjustments as adj
from apps.inventory.services.adjustments import AdjLineIn
from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def accounts(company, boss, coa):  # noqa: F811
    return adj.set_inventory_accounts(actor=boss, company=company, inventory=coa["1200"], adjustment=coa["5100"])


@pytest.fixture
def policy(company, boss, roles):
    return approvals.save_policy(
        actor=boss, policy=None, data={"company": company, "doc_type": "stock_adjustment", "name": "adj", "min_amount": D(0)},
        steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}])


@pytest.fixture
def manager(make_user, roles, grant, company):
    return grant(make_user("mgr@x.com"), roles["approver1"], company).user


@pytest.fixture
def stock(move, v1, loc_a1):
    receive(move, v1, loc_a1, 10, 6)


def qty(variant, loc):
    q = StockQuant.objects.unscoped().filter(variant=variant, location=loc).first()
    return q.quantity if q else D(0)


def make(boss, company, branch_a, lines, reason="count_correction", memo=""):
    return adj.create_adjustment(actor=boss, company=company, branch=branch_a, reason_code=reason, memo=memo, lines=lines)


def approve(adjustment, boss, manager):
    adj.submit_adjustment(actor=boss, adjustment=adjustment)
    from apps.core.models import ApprovalRequest
    req = ApprovalRequest.objects.unscoped().get(doc_type="stock_adjustment", doc_id=str(adjustment.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    adjustment.refresh_from_db()
    return adjustment


# --- creating --------------------------------------------------------------------------------------------
def test_create_makes_a_numbered_draft_and_changes_no_stock(boss, company, branch_a, v1, loc_a1, stock):
    a = make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-2))])
    assert a.status == "draft" and a.reference.startswith("ADJ/")
    assert qty(v1, loc_a1) == D(10)
    assert StockMove.objects.unscoped().filter(move_type="adjustment").count() == 0


@pytest.mark.parametrize("line,code", [
    (dict(delta="0"), "bad_quantity"),
    (dict(delta="1"), "unit_cost_required"),
    (dict(delta="-1", cost="5"), "cost_not_allowed"),
    (dict(delta="1.00001", cost="1"), "bad_quantity"),
    (dict(delta="1", cost="-1"), "bad_unit_cost"),
])
def test_bad_lines_are_refused(boss, company, branch_a, v1, loc_a1, line, code):
    ln = AdjLineIn(v1.pk, loc_a1.pk, D(line["delta"]), unit_cost=D(line["cost"]) if "cost" in line else None)
    with pytest.raises(ValidationFailure) as e:
        make(boss, company, branch_a, [ln])
    assert e.value.code == code
    assert StockAdjustment.objects.unscoped().count() == 0


def test_no_lines_other_branch_location_and_memo_rules(boss, company, branch_a, v1, loc_a1, loc_b1):
    with pytest.raises(ValidationFailure) as e:
        make(boss, company, branch_a, [])
    assert e.value.code == "no_lines"
    with pytest.raises(ValidationFailure) as e:
        make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_b1.pk, D(-1))])
    assert e.value.code == "location_branch_mismatch"
    with pytest.raises(ValidationFailure) as e:
        make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))], reason="other")
    assert e.value.code == "memo_required"
    with pytest.raises(ValidationFailure) as e:
        make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))], reason="vibes")
    assert e.value.code == "bad_reason"


def test_creating_needs_permission(make_user, company, branch_a, v1, loc_a1):
    with pytest.raises(PermissionFailure):
        make(make_user("nobody@x.com"), company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))])


# --- approval gates stock --------------------------------------------------------------------------------
def test_submit_without_a_policy_is_blocked_and_stays_draft(boss, company, branch_a, v1, loc_a1, stock):
    a = make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))])
    with pytest.raises(Conflict) as e:
        adj.submit_adjustment(actor=boss, adjustment=a)
    assert e.value.code == "no_approval_policy"
    a.refresh_from_db()
    assert a.status == "draft"


def test_nothing_posts_until_approved(boss, company, branch_a, v1, loc_a1, stock, policy, accounts, period):  # noqa: F811
    a = make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-2))])
    for _ in range(2):  # draft, then pending
        with pytest.raises(Conflict) as e:
            adj.post_adjustment(actor=boss, adjustment=a)
        assert e.value.code == "not_approved"
        adj.submit_adjustment(actor=boss, adjustment=a) if a.status == "draft" else None
        a.refresh_from_db()
    assert a.status == "pending_approval" and a.estimated_value == D(12)  # 2 x average cost 6
    assert qty(v1, loc_a1) == D(10)


def test_approved_adjustment_posts_stock_and_a_balanced_loss_journal(boss, manager, company, branch_a, v1, loc_a1, stock, policy,
                                                                    accounts, period, coa):  # noqa: F811
    a = approve(make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-2))], reason="damage"), boss, manager)
    assert a.status == "approved" and qty(v1, loc_a1) == D(10)
    adj.post_adjustment(actor=boss, adjustment=a, entry_date=date(2026, 11, 15))
    a.refresh_from_db()
    assert a.status == "completed" and qty(v1, loc_a1) == D(8)
    mv = StockMove.objects.unscoped().get(source_type="stock_adjustment", source_id=str(a.pk))
    assert mv.move_type == "adjustment"
    e = JournalEntry.objects.unscoped().get(source_type="stock_adjustment", source_id=str(a.pk))
    rows = {(ln.account.code, ln.debit, ln.credit) for ln in JournalLine.objects.unscoped().filter(entry=e).select_related("account")}
    assert rows == {("5100", D(12), D(0)), ("1200", D(0), D(12))}  # Dr adjustment expense, Cr inventory
    assert [h.to_status for h in StatusHistory.objects.unscoped().filter(doc_type="stock_adjustment", doc_id=str(a.pk))] == [
        "submitted", "pending_approval", "approved", "processing", "completed"]


def test_found_stock_posts_a_gain_at_the_stated_cost(boss, manager, company, branch_a, v1, loc_a1, stock, policy, accounts,
                                                    period, coa):  # noqa: F811
    a = approve(make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(3), unit_cost=D(7))], reason="found"), boss, manager)
    adj.post_adjustment(actor=boss, adjustment=a, entry_date=date(2026, 11, 15))
    assert qty(v1, loc_a1) == D(13)
    e = JournalEntry.objects.unscoped().get(source_type="stock_adjustment", source_id=str(a.pk))
    rows = {(ln.account.code, ln.debit, ln.credit) for ln in JournalLine.objects.unscoped().filter(entry=e).select_related("account")}
    assert rows == {("1200", D(21), D(0)), ("5100", D(0), D(21))}


def test_a_second_post_is_refused(boss, manager, company, branch_a, v1, loc_a1, stock, policy, accounts, period):  # noqa: F811
    a = approve(make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))]), boss, manager)
    adj.post_adjustment(actor=boss, adjustment=a, entry_date=date(2026, 11, 15))
    with pytest.raises(Conflict) as e:
        adj.post_adjustment(actor=boss, adjustment=a, entry_date=date(2026, 11, 15))
    assert e.value.code == "not_approved"
    assert StockMove.objects.unscoped().filter(source_type="stock_adjustment").count() == 1
    assert qty(v1, loc_a1) == D(9)


def test_rejected_adjustment_never_posts(boss, manager, company, branch_a, v1, loc_a1, stock, policy, accounts, period):  # noqa: F811
    from apps.core.models import ApprovalRequest
    a = make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))])
    adj.submit_adjustment(actor=boss, adjustment=a)
    req = ApprovalRequest.objects.unscoped().get(doc_type="stock_adjustment", doc_id=str(a.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="reject", comment="recount")
    a.refresh_from_db()
    assert a.status == "rejected"
    with pytest.raises(Conflict):
        adj.post_adjustment(actor=boss, adjustment=a, entry_date=date(2026, 11, 15))
    assert qty(v1, loc_a1) == D(10)


def test_the_creator_cannot_approve_their_own_adjustment(boss, company, branch_a, v1, loc_a1, stock, policy, roles, grant, accounts):  # noqa: F811
    from apps.core.models import ApprovalRequest
    grant(boss, roles["approver1"], company)
    a = make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))])
    adj.submit_adjustment(actor=boss, adjustment=a)
    req = ApprovalRequest.objects.unscoped().get(doc_type="stock_adjustment", doc_id=str(a.pk))
    with pytest.raises(PermissionFailure):
        approvals.decide(actor=boss, request_id=req.pk, decision="approve")


def test_low_risk_company_setting_auto_approves(boss, company, branch_a, v1, loc_a1, stock):
    company.auto_approve_doc_types = ["stock_adjustment"]
    company.save()
    a = make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))])
    adj.submit_adjustment(actor=boss, adjustment=a)
    a.refresh_from_db()
    assert a.status == "approved"


# --- failure leaves everything untouched -----------------------------------------------------------------
def test_not_enough_stock_at_posting_changes_nothing(boss, manager, company, branch_a, v1, loc_a1, stock, policy, accounts,
                                                    period):  # noqa: F811
    a = approve(make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-11))]), boss, manager)
    with pytest.raises(Conflict) as e:
        adj.post_adjustment(actor=boss, adjustment=a, entry_date=date(2026, 11, 15))
    assert e.value.code == "insufficient_stock"
    a.refresh_from_db()
    assert a.status == "approved" and qty(v1, loc_a1) == D(10)
    assert StockMove.objects.unscoped().filter(source_type="stock_adjustment").count() == 0
    assert not JournalEntry.objects.unscoped().filter(source_type="stock_adjustment").exists()


def test_posting_needs_the_inventory_accounts(boss, manager, company, branch_a, v1, loc_a1, stock, policy, period):  # noqa: F811
    a = approve(make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))]), boss, manager)
    with pytest.raises(Conflict) as e:
        adj.post_adjustment(actor=boss, adjustment=a, entry_date=date(2026, 11, 15))
    assert e.value.code == "inventory_accounts_missing"
    a.refresh_from_db()
    assert a.status == "approved" and qty(v1, loc_a1) == D(10)


def test_posting_needs_its_own_permission(boss, manager, make_user, grant, company, branch_a, v1, loc_a1, stock, policy, accounts,
                                          period):  # noqa: F811
    a = approve(make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))]), boss, manager)
    maker = Role.objects.create(name="AdjMaker", permissions=["inventory.adjustment.create", "inventory.adjustment.view"])
    u = grant(make_user("maker@x.com"), maker, company).user
    with pytest.raises(PermissionFailure):
        adj.post_adjustment(actor=u, adjustment=a, entry_date=date(2026, 11, 15))


def test_cancelling_a_draft_or_approved_adjustment(boss, manager, company, branch_a, v1, loc_a1, stock, policy):
    d = make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))])
    adj.cancel_adjustment(actor=boss, adjustment=d, reason="mistake")
    assert StockAdjustment.objects.unscoped().get(pk=d.pk).status == "cancelled"
    ap = approve(make(boss, company, branch_a, [AdjLineIn(v1.pk, loc_a1.pk, D(-1))]), boss, manager)
    adj.cancel_adjustment(actor=boss, adjustment=ap, reason="not needed")
    assert StockAdjustment.objects.unscoped().get(pk=ap.pk).status == "cancelled"
    assert qty(v1, loc_a1) == D(10)


# --- API and scope ---------------------------------------------------------------------------------------
def test_api_flow_and_branch_scope(boss, manager, company, branch_a, branch_b, v1, loc_a1, stock, policy, accounts, period,  # noqa: F811
                                   make_user, grant, roles):  # noqa: F811, ARG001
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    body = {"company": company.pk, "branch": branch_a.pk, "reason_code": "damage", "memo": "",
            "lines": [{"variant": v1.pk, "location": loc_a1.pk, "quantity_delta": "-2"}]}
    r = c.post("/api/v1/inventory/adjustments/", body, format="json")
    assert r.status_code == 201, r.content
    pk = r.json()["id"]
    assert r.json()["status"] == "draft" and len(r.json()["lines"]) == 1
    assert c.post(f"/api/v1/inventory/adjustments/{pk}/post/", {"entry_date": "2026-11-15"}, format="json").status_code == 409
    assert c.post(f"/api/v1/inventory/adjustments/{pk}/submit/").json()["status"] == "pending_approval"
    from apps.core.models import ApprovalRequest
    req = ApprovalRequest.objects.unscoped().get(doc_type="stock_adjustment", doc_id=str(pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    done = c.post(f"/api/v1/inventory/adjustments/{pk}/post/", {"entry_date": "2026-11-15"}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "completed"
    # a branch-B user cannot see branch A's adjustment
    viewer = Role.objects.create(name="AdjViewer", permissions=["inventory.adjustment.view"])
    b = grant(make_user("bb@x.com"), viewer, company, branch_b).user
    cb = APIClient()
    cb.force_authenticate(b)
    assert cb.get("/api/v1/inventory/adjustments/").json()["results"] == []
    assert cb.get(f"/api/v1/inventory/adjustments/{pk}/").status_code == 404


def test_inventory_accounts_api_round_trip(boss, company, coa):  # noqa: F811
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    first = c.get(f"/api/v1/inventory/accounts/?company={company.pk}").json()
    assert first["complete"] is False and first["roles"]["inventory"]["account"] is None
    assert first["roles"]["inventory"]["options"] and first["roles"]["adjustment"]["options"]
    inv = first["roles"]["inventory"]["options"][0]["id"]
    adj = first["roles"]["adjustment"]["options"][0]["id"]
    r = c.put("/api/v1/inventory/accounts/", {"company": company.pk, "inventory": inv, "adjustment": adj}, format="json")
    assert r.status_code == 200 and r.json()["complete"] is True
    bad = c.put("/api/v1/inventory/accounts/", {"company": company.pk, "inventory": adj, "adjustment": adj}, format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "account_type_mismatch"
    assert c.put("/api/v1/inventory/accounts/", {"company": company.pk, "inventory": inv, "adjustment": 999999}, format="json").json()["code"] == "unknown_account"
