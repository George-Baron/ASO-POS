"""Acceptance criterion 6: threshold rule, two-step approval, creator != approver."""

from decimal import Decimal

import pytest

from apps.core import events
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalRequest, AuditEvent, Notification, OutboxEvent
from apps.core.services import approvals

pytestmark = pytest.mark.django_db


@pytest.fixture
def people(make_user, roles, grant, company, branch_a):
    creator = make_user("creator@x.com")
    a1 = make_user("a1@x.com")
    a2 = make_user("a2@x.com")
    grant(creator, roles["creator"], company, branch_a)
    grant(a1, roles["approver1"], company)
    grant(a2, roles["approver2"], company)
    return creator, a1, a2


@pytest.fixture
def policy(admin_user, company, roles):
    """Purchase orders from NGN 100,000 need two steps; from 5,000,000 the same two steps still apply."""
    return approvals.save_policy(
        actor=admin_user, policy=None,
        data={"company": company, "doc_type": "purchase_order", "name": "PO over 100k", "min_amount": Decimal("100000")},
        steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]},
               {"order": 2, "name": "Finance", "approver_role": roles["approver2"]}],
    )


def submit(creator, company, branch, amount, doc_id="PO-1", **kw):
    return approvals.submit(actor=creator, company=company, branch=branch, doc_type="purchase_order",
                            doc_id=doc_id, amount=Decimal(amount), **kw)


def test_no_matching_policy_blocks_and_is_audited(people, policy, company, branch_a):
    """Fail closed: an amount no policy covers is refused, not waved through."""
    creator, *_ = people
    with pytest.raises(Conflict) as exc:
        submit(creator, company, branch_a, "99999.99")
    assert exc.value.code == "no_approval_policy"
    assert not ApprovalRequest.objects.unscoped().exists()
    assert AuditEvent.objects.unscoped().filter(action="approval.blocked_no_policy").exists()
    assert OutboxEvent.objects.filter(name=events.APPROVAL_APPROVED).count() == 0


def test_document_type_with_no_policy_at_all_is_blocked(people, company, branch_a):
    creator, *_ = people
    with pytest.raises(Conflict):
        submit(creator, company, branch_a, "10")


def test_company_low_risk_list_auto_approves_and_is_audited(people, policy, company, branch_a):
    creator, *_ = people
    company.auto_approve_doc_types = ["purchase_order"]
    company.save()
    req = submit(creator, company, branch_a, "99999.99")
    assert req.status == "approved" and req.policy is None
    ev = AuditEvent.objects.unscoped().get(action="approval.auto_approved", object_id=str(req.pk))
    assert "low-risk" in str(ev.extra)
    assert OutboxEvent.objects.filter(name=events.APPROVAL_APPROVED).count() == 1


def test_low_risk_list_does_not_bypass_a_matching_policy(people, policy, company, branch_a):
    creator, *_ = people
    company.auto_approve_doc_types = ["purchase_order"]
    company.save()
    assert submit(creator, company, branch_a, "100000").status == "pending"


def test_at_threshold_requires_approval(people, policy, company, branch_a):
    creator, *_ = people
    req = submit(creator, company, branch_a, "100000")
    assert req.status == "pending" and req.current_step == 1 and req.policy_id == policy.pk


def test_two_step_flow_in_order(people, policy, company, branch_a):
    creator, a1, a2 = people
    req = submit(creator, company, branch_a, "250000")
    # step 2 approver cannot jump the queue
    with pytest.raises(PermissionFailure):
        approvals.decide(actor=a2, request_id=req.pk, decision="approve")
    req = approvals.decide(actor=a1, request_id=req.pk, decision="approve", comment="ok")
    assert req.status == "pending" and req.current_step == 2
    req = approvals.decide(actor=a2, request_id=req.pk, decision="approve")
    assert req.status == "approved" and req.current_step is None and req.decided_at
    assert [d.step_order for d in req.decisions.all()] == [1, 2]
    assert OutboxEvent.objects.filter(name=events.APPROVAL_APPROVED).count() == 1


def test_creator_cannot_approve_own_request_even_with_the_role(people, policy, company, branch_a, grant, roles):
    creator, *_ = people
    grant(creator, roles["approver1"], company)  # now holds the step role too
    req = submit(creator, company, branch_a, "250000")
    with pytest.raises(PermissionFailure) as e:
        approvals.decide(actor=creator, request_id=req.pk, decision="approve")
    assert e.value.code == "sod_creator"
    assert ApprovalRequest.objects.unscoped().get(pk=req.pk).status == "pending"


def test_poster_cannot_approve(people, policy, make_user, grant, roles, company, branch_a):
    creator, a1, _ = people
    req = submit(creator, company, branch_a, "250000", poster=a1)
    with pytest.raises(PermissionFailure) as e:
        approvals.decide(actor=a1, request_id=req.pk, decision="approve")
    assert e.value.code == "sod_poster"


def test_one_person_cannot_approve_two_steps(people, policy, company, branch_a, grant, roles):
    creator, a1, _ = people
    grant(a1, roles["approver2"], company)  # a1 now also qualifies for step 2
    req = submit(creator, company, branch_a, "250000")
    approvals.decide(actor=a1, request_id=req.pk, decision="approve")
    with pytest.raises(PermissionFailure) as e:
        approvals.decide(actor=a1, request_id=req.pk, decision="approve")
    assert e.value.code == "sod_distinct"


def test_sod_flags_are_configurable_per_policy(people, policy, company, branch_a, admin_user, grant, roles):
    creator, a1, a2 = people
    approvals.save_policy(actor=admin_user, policy=policy, data={"creator_cannot_approve": False}, steps=None)
    grant(creator, roles["approver1"], company)
    req = submit(creator, company, branch_a, "250000")
    assert approvals.decide(actor=creator, request_id=req.pk, decision="approve").current_step == 2


def test_wrong_role_cannot_decide(people, policy, company, branch_a, make_user, roles, grant):
    creator, *_ = people
    stranger = make_user()
    grant(stranger, roles["viewer"], company)
    req = submit(creator, company, branch_a, "250000")
    with pytest.raises(PermissionFailure):
        approvals.decide(actor=stranger, request_id=req.pk, decision="approve")


def test_branch_scoped_approver_only_covers_their_branch(people, policy, company, branch_a, branch_b, make_user,
                                                         grant, roles):
    creator, *_ = people
    b_approver = make_user()
    grant(b_approver, roles["approver1"], company, branch_b)
    req = submit(creator, company, branch_a, "250000")
    with pytest.raises(PermissionFailure):
        approvals.decide(actor=b_approver, request_id=req.pk, decision="approve")


def test_rejection_is_terminal(people, policy, company, branch_a):
    creator, a1, a2 = people
    req = submit(creator, company, branch_a, "250000")
    req = approvals.decide(actor=a1, request_id=req.pk, decision="reject", comment="too expensive")
    assert req.status == "rejected"
    with pytest.raises(Conflict):
        approvals.decide(actor=a2, request_id=req.pk, decision="approve")
    assert OutboxEvent.objects.filter(name=events.APPROVAL_REJECTED).count() == 1
    assert Notification.objects.filter(user=creator, kind="approval.reject").exists()


def test_only_one_pending_request_per_document(people, policy, company, branch_a):
    creator, *_ = people
    submit(creator, company, branch_a, "250000", doc_id="PO-7")
    with pytest.raises(Conflict) as e:
        submit(creator, company, branch_a, "250000", doc_id="PO-7")
    assert e.value.code == "already_pending"


def test_resubmission_allowed_after_rejection(people, policy, company, branch_a):
    creator, a1, _ = people
    req = submit(creator, company, branch_a, "250000", doc_id="PO-8")
    approvals.decide(actor=a1, request_id=req.pk, decision="reject")
    again = submit(creator, company, branch_a, "250000", doc_id="PO-8")
    assert again.status == "pending" and again.pk != req.pk


def test_cancel(people, policy, company, branch_a, make_user, roles, grant):
    creator, a1, _ = people
    req = submit(creator, company, branch_a, "250000")
    stranger = make_user()
    grant(stranger, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        approvals.cancel(actor=stranger, request_id=req.pk)
    assert approvals.cancel(actor=creator, request_id=req.pk).status == "cancelled"
    with pytest.raises(Conflict):
        approvals.decide(actor=a1, request_id=req.pk, decision="approve")


def test_highest_matching_threshold_wins(people, policy, company, branch_a, admin_user, roles):
    creator, *_ = people
    approvals.save_policy(
        actor=admin_user, policy=None,
        data={"company": company, "doc_type": "purchase_order", "name": "PO over 1m", "min_amount": Decimal("1000000")},
        steps=[{"order": 1, "approver_role": roles["approver2"]}],
    )
    big = submit(creator, company, branch_a, "2000000", doc_id="PO-BIG")
    assert big.policy.name == "PO over 1m"
    mid = submit(creator, company, branch_a, "200000", doc_id="PO-MID")
    assert mid.policy.name == "PO over 100k"


def test_inactive_policy_is_ignored(people, policy, company, branch_a, admin_user):
    creator, *_ = people
    approvals.save_policy(actor=admin_user, policy=policy, data={"is_active": False}, steps=None)
    with pytest.raises(Conflict):
        submit(creator, company, branch_a, "999999")


def test_policy_validation(admin_user, company, roles):
    with pytest.raises(ValidationFailure):
        approvals.save_policy(actor=admin_user, policy=None, steps=[],
                              data={"company": company, "doc_type": "x", "name": "x"})
    with pytest.raises(ValidationFailure):
        approvals.save_policy(actor=admin_user, policy=None,
                              data={"company": company, "doc_type": "x", "name": "x"},
                              steps=[{"order": 1, "approver_role": roles["approver1"]},
                                     {"order": 1, "approver_role": roles["approver2"]}])


def test_policy_management_requires_permission(make_user, roles, grant, company):
    u = make_user()
    grant(u, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        approvals.save_policy(actor=u, policy=None, data={"company": company, "doc_type": "x", "name": "x"},
                              steps=[{"order": 1, "approver_role": roles["approver1"]}])


def test_submitter_needs_create_permission(make_user, roles, grant, company, branch_a, policy):
    viewer = make_user()
    grant(viewer, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        submit(viewer, company, branch_a, "250000")


def test_approvers_are_notified_but_not_the_creator(people, policy, company, branch_a):
    creator, a1, a2 = people
    submit(creator, company, branch_a, "250000")
    assert Notification.objects.filter(user=a1, kind="approval.requested").count() == 1
    assert not Notification.objects.filter(user=a2).exists()  # not their step yet
    assert not Notification.objects.filter(user=creator).exists()


def test_every_engine_action_is_audited(people, policy, company, branch_a):
    creator, a1, a2 = people
    req = submit(creator, company, branch_a, "250000")
    approvals.decide(actor=a1, request_id=req.pk, decision="approve")
    approvals.decide(actor=a2, request_id=req.pk, decision="approve")
    actions = list(AuditEvent.objects.unscoped().filter(object_type="core.approvalrequest", object_id=str(req.pk))
                   .order_by("id").values_list("action", flat=True))
    assert actions == ["approval.submit", "approval.approve_step", "approval.approve"]
    assert AuditEvent.objects.unscoped().filter(action="approvalpolicy.create").exists()


def test_numbering_is_used_for_references(people, policy, company, branch_a):
    creator, *_ = people
    r1 = submit(creator, company, branch_a, "250000", doc_id="A")
    r2 = submit(creator, company, branch_a, "250000", doc_id="B")
    assert r1.reference.startswith("APR/") and r1.reference.endswith("/00001")
    assert r2.reference.endswith("/00002")


def test_sync_event_handler_failure_rolls_back_the_decision(people, policy, company, branch_a):
    creator, a1, a2 = people
    req = submit(creator, company, branch_a, "250000")
    approvals.decide(actor=a1, request_id=req.pk, decision="approve")

    def boom(_payload):
        raise RuntimeError("downstream module failed")

    events.subscribe(events.APPROVAL_APPROVED, boom)
    try:
        with pytest.raises(RuntimeError):
            approvals.decide(actor=a2, request_id=req.pk, decision="approve")
    finally:
        events._sync_handlers[events.APPROVAL_APPROVED].remove(boom)
    assert ApprovalRequest.objects.unscoped().get(pk=req.pk).status == "pending"  # atomic: nothing half-done


# --- through the API --------------------------------------------------------------------------------------------
def test_api_end_to_end(api_as, people, policy, company, branch_a):
    creator, a1, a2 = people
    r = api_as(creator).post("/api/v1/approvals/", {
        "company": company.pk, "branch": branch_a.pk, "doc_type": "purchase_order", "doc_id": "PO-API",
        "amount": "500000.00", "summary": "Shelving"}, format="json")
    assert r.status_code == 201, r.content
    rid = r.json()["id"]
    assert r.json()["status"] == "pending"
    # creator cannot approve through the API either
    assert api_as(creator).post(f"/api/v1/approvals/{rid}/approve/", {}, format="json").status_code == 403
    assert api_as(a1).post(f"/api/v1/approvals/{rid}/approve/", {"comment": "ok"}, format="json").status_code == 200
    done = api_as(a2).post(f"/api/v1/approvals/{rid}/approve/", {}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "approved"
    assert len(done.json()["decisions"]) == 2
    again = api_as(a2).post(f"/api/v1/approvals/{rid}/approve/", {}, format="json")
    assert again.status_code == 409


def test_api_approver_in_other_branch_cannot_even_see_request(api_as, people, policy, company, branch_a, branch_b,
                                                              make_user, roles, grant):
    creator, *_ = people
    req = submit(creator, company, branch_a, "250000")
    outsider = make_user()
    grant(outsider, roles["approver1"], company, branch_b)
    c = api_as(outsider)
    assert c.get(f"/api/v1/approvals/{req.pk}/").status_code == 404
    assert c.post(f"/api/v1/approvals/{req.pk}/approve/", {}, format="json").status_code == 404
    assert c.get("/api/v1/approvals/").json()["count"] == 0


def test_api_policy_crud_with_steps(api_as, admin_user, company, roles):
    c = api_as(admin_user)
    body = {"company": company.pk, "doc_type": "discount", "name": "Discount >20%", "min_amount": "0",
            "steps": [{"order": 1, "name": "Manager", "approver_role": roles["approver1"].pk}]}
    r = c.post("/api/v1/approval-policies/", body, format="json")
    assert r.status_code == 201, r.content
    pid = r.json()["id"]
    r = c.patch(f"/api/v1/approval-policies/{pid}/", {"steps": [
        {"order": 1, "approver_role": roles["approver1"].pk}, {"order": 2, "approver_role": roles["approver2"].pk}]},
        format="json")
    assert r.status_code == 200 and len(r.json()["steps"]) == 2
    bad = c.post("/api/v1/approval-policies/", {**body, "min_amount": "10", "max_amount": "5"}, format="json")
    assert bad.status_code == 400


def test_api_notifications_flow(api_as, people, policy, company, branch_a):
    creator, a1, _ = people
    submit(creator, company, branch_a, "250000")
    c = api_as(a1)
    assert c.get("/api/v1/notifications/unread-count/").json() == {"unread": 1}
    n = c.get("/api/v1/notifications/").json()["results"][0]
    assert n["title"].startswith("Approval needed")
    assert c.post(f"/api/v1/notifications/{n['id']}/read/").status_code == 204
    assert c.get("/api/v1/notifications/unread-count/").json() == {"unread": 0}
    assert api_as(creator).get("/api/v1/notifications/").json()["count"] == 0  # not someone else's


def test_low_risk_list_is_settable_through_the_company_api(api_as, platform_admin, company):
    r = api_as(platform_admin).patch(f"/api/v1/companies/{company.pk}/", {"auto_approve_doc_types": ["stock_note"]},
                                     format="json")
    assert r.status_code == 200, r.content
    company.refresh_from_db()
    assert company.auto_approve_doc_types == ["stock_note"]


def test_approval_references_do_not_collide_across_branches_or_head_office(company, branch_a, branch_b, roles, admin_user):
    """Numbers run per branch, so the first approval of every branch (and of head office) is APR/<year>/00001."""
    from apps.core.services import approvals as ap
    ap.save_policy(actor=admin_user, policy=None, data={"company": company, "doc_type": "t", "name": "t", "min_amount": Decimal("0")},
                   steps=[{"order": 1, "approver_role": roles["approver1"]}])
    refs = [ap.submit(actor=admin_user, company=company, branch=b, doc_type="t", doc_id=str(i), amount=Decimal("1")).reference
            for i, b in enumerate([None, branch_a, branch_b])]
    assert len(refs) == 3 and all(r.endswith("00001") for r in refs)
