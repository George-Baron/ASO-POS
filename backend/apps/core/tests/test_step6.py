"""Step 6: one status history for every document, approvals centre, delegation, escalation, locked approved documents."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalDelegation, ApprovalRequest, AuditEvent, Notification, StatusHistory
from apps.core.models.workflow import DocumentLocked
from apps.core.services import approvals, status_triggers, workflow
from apps.core.tests.testdocs.models import SampleDoc

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def registered():
    workflow.register("sample_doc", model=SampleDoc)
    yield
    workflow._registry.pop("sample_doc", None)


@pytest.fixture
def people(make_user, roles, grant, company, branch_a):
    creator, a1, a2, other = (make_user(f"{n}@x.com") for n in ("creator", "a1", "a2", "other"))
    grant(creator, roles["creator"], company, branch_a)
    grant(a1, roles["approver1"], company)
    grant(a2, roles["approver2"], company)
    grant(other, roles["approver1"], company)
    return creator, a1, a2, other


def policy(admin_user, company, roles, doc_type="sample_doc", steps=1):
    st = [{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}]
    if steps == 2:
        st.append({"order": 2, "name": "Finance", "approver_role": roles["approver2"]})
    return approvals.save_policy(actor=admin_user, policy=None, data={"company": company, "doc_type": doc_type, "name": doc_type}, steps=st)


@pytest.fixture
def doc(company, branch_a):
    return SampleDoc.objects.unscoped().create(company=company, branch=branch_a)


# ---- 1. one history for everything, even raw SQL -----------------------------------------------------
def test_raw_sql_cannot_change_a_workflow_documents_status(doc):
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as c:
        c.execute("update testdocs_sampledoc set status='approved' where id=%s", [doc.pk])
    doc.refresh_from_db()
    assert doc.status == "draft"


def test_every_status_table_is_covered_by_a_trigger():
    with connection.cursor() as c:
        c.execute("select event_object_table from information_schema.triggers where trigger_name like 'aso_status_trg_%'")
        have = {r[0] for r in c.fetchall()}
    missing = status_triggers.covered_tables() - have
    assert not missing, f"no status trigger on: {sorted(missing)}"
    assert len(have) >= 15


def test_workflow_document_history_names_the_actor_at_every_step(doc, admin_user, people, company, roles):
    creator, a1, *_ = people
    policy(admin_user, company, roles)
    workflow.request_approval(doc, actor=creator, amount=Decimal("10"))
    req = ApprovalRequest.objects.unscoped().get(doc_id=str(doc.pk))
    approvals.decide(actor=a1, request_id=req.pk, decision="approve")
    rows = list(StatusHistory.objects.unscoped().filter(doc_type="sample_doc", doc_id=str(doc.pk)).order_by("id"))
    assert [(r.from_status, r.to_status) for r in rows] == [("draft", "submitted"), ("submitted", "pending_approval"), ("pending_approval", "approved")]
    assert all(r.actor_id for r in rows)


# ---- 3. separation of duties ------------------------------------------------------------------------
def test_creator_cannot_approve_their_own_document_through_the_api(api_as, doc, admin_user, company, roles, make_user, grant, branch_a):
    boss = make_user("both@x.com")
    grant(boss, roles["creator"], company, branch_a)
    grant(boss, roles["approver1"], company)
    policy(admin_user, company, roles)
    workflow.request_approval(doc, actor=boss, amount=Decimal("10"))
    req = ApprovalRequest.objects.unscoped().get(doc_id=str(doc.pk))
    r = api_as(boss).post(f"/api/v1/approvals/{req.pk}/approve/", {}, format="json")
    assert r.status_code == 403 and r.json()["code"] == "sod_creator"
    doc.refresh_from_db()
    assert doc.status == "pending_approval"


# ---- 4. fail closed: no approver ---------------------------------------------------------------------
def test_no_approver_leaves_it_pending_and_alerts_the_administrators(doc, admin_user, company, roles, make_user, grant, branch_a):
    policy(admin_user, company, roles)  # approver1 role, but nobody holds it
    creator = make_user("lonely@x.com")
    grant(creator, roles["creator"], company, branch_a)
    workflow.request_approval(doc, actor=creator, amount=Decimal("10"))
    doc.refresh_from_db()
    assert doc.status == "pending_approval"
    assert AuditEvent.objects.unscoped().filter(action="approval.no_approver").exists()
    assert Notification.objects.filter(user=admin_user, kind="approval.no_approver").exists()
    row = approvals.centre(actor=admin_user, company_id=company.pk)[0]
    assert row["no_approver"] is True


def test_the_only_approver_being_the_requester_counts_as_no_approver(doc, admin_user, company, roles, make_user, grant, branch_a):
    policy(admin_user, company, roles)
    solo = make_user("solo@x.com")
    grant(solo, roles["creator"], company, branch_a)
    grant(solo, roles["approver1"], company)
    workflow.request_approval(doc, actor=solo, amount=Decimal("10"))
    assert Notification.objects.filter(user=admin_user, kind="approval.no_approver").exists()


# ---- 5. delegation ----------------------------------------------------------------------------------
def test_a_delegate_can_decide_until_the_end_date_then_not(doc, admin_user, people, company, roles, make_user, grant):
    creator, a1, *_ = people
    stand_in = make_user("standin@x.com")
    policy(admin_user, company, roles)
    d = approvals.delegate(actor=a1, company=company, delegate_to=stand_in, ends_at=timezone.now() + timedelta(days=2), reason="leave")
    workflow.request_approval(doc, actor=creator, amount=Decimal("10"))
    req = ApprovalRequest.objects.unscoped().get(doc_id=str(doc.pk))
    ApprovalDelegation.objects.unscoped().filter(pk=d.pk).update(starts_at=timezone.now() - timedelta(hours=2), ends_at=timezone.now() - timedelta(minutes=1))
    with pytest.raises(PermissionFailure):
        approvals.decide(actor=stand_in, request_id=req.pk, decision="approve")  # expired
    ApprovalDelegation.objects.unscoped().filter(pk=d.pk).update(ends_at=timezone.now() + timedelta(days=1))
    approvals.decide(actor=stand_in, request_id=req.pk, decision="approve", comment="covering")
    dec = req.decisions.get()
    assert dec.decided_by_id == stand_in.pk and dec.on_behalf_of_id == a1.pk
    doc.refresh_from_db()
    assert doc.status == "approved"


def test_a_delegate_cannot_approve_what_the_delegator_created(doc, admin_user, company, roles, make_user, grant, branch_a):
    boss, stand_in, helper = make_user("boss@x.com"), make_user("si@x.com"), make_user("h@x.com")
    grant(boss, roles["creator"], company, branch_a)
    grant(boss, roles["approver1"], company)
    grant(helper, roles["approver1"], company)
    policy(admin_user, company, roles)
    approvals.delegate(actor=boss, company=company, delegate_to=stand_in, ends_at=timezone.now() + timedelta(days=2), reason="leave")
    workflow.request_approval(doc, actor=boss, amount=Decimal("10"))
    req = ApprovalRequest.objects.unscoped().get(doc_id=str(doc.pk))
    with pytest.raises(PermissionFailure) as e:
        approvals.decide(actor=stand_in, request_id=req.pk, decision="approve")
    assert e.value.code == "sod_delegator"
    assert not any(u.pk == stand_in.pk for u, _ in approvals.eligible_approvers(req, req.policy.steps.get()))
    approvals.decide(actor=helper, request_id=req.pk, decision="approve")  # someone else still can


def test_delegation_rules(admin_user, people, company):
    _, a1, _, other = people
    with pytest.raises(ValidationFailure):
        approvals.delegate(actor=a1, company=company, delegate_to=a1, ends_at=timezone.now() + timedelta(days=1), reason="x")
    with pytest.raises(ValidationFailure) as e:
        approvals.delegate(actor=a1, company=company, delegate_to=other, ends_at=timezone.now() + timedelta(days=200), reason="x")
    assert e.value.code == "too_long"
    with pytest.raises(ValidationFailure):
        approvals.delegate(actor=a1, company=company, delegate_to=other, ends_at=timezone.now() - timedelta(days=1), reason="x")
    with pytest.raises(PermissionFailure):  # someone who cannot approve cannot lend approving
        approvals.delegate(actor=people[0], company=company, delegate_to=other, ends_at=timezone.now() + timedelta(days=1), reason="x")


def test_revoked_delegation_stops_working(doc, admin_user, people, company, roles, make_user):
    creator, a1, *_ = people
    si = make_user("si2@x.com")
    policy(admin_user, company, roles)
    d = approvals.delegate(actor=a1, company=company, delegate_to=si, ends_at=timezone.now() + timedelta(days=2), reason="leave")
    approvals.revoke_delegation(actor=a1, delegation=d)
    workflow.request_approval(doc, actor=creator, amount=Decimal("10"))
    req = ApprovalRequest.objects.unscoped().get(doc_id=str(doc.pk))
    with pytest.raises(PermissionFailure):
        approvals.decide(actor=si, request_id=req.pk, decision="approve")


# ---- 2. the centre -------------------------------------------------------------------------------------
def test_centre_views(doc, admin_user, people, company, roles, make_user, grant):
    creator, a1, *_ = people
    si = make_user("si3@x.com")
    grant(si, roles["creator"], company)  # can look, cannot decide in own right
    grant(creator, roles["creator"], company)
    policy(admin_user, company, roles)
    approvals.delegate(actor=a1, company=company, delegate_to=si, ends_at=timezone.now() + timedelta(days=2), reason="leave")
    workflow.request_approval(doc, actor=creator, amount=Decimal("123.45"), summary="Sample for approval")
    from apps.core.models import Company
    pend = approvals.centre(actor=admin_user, company_id=company.pk, view="pending")
    assert len(pend) == 1 and pend[0]["amount"] == "123.4500" and pend[0]["requested_by"] == "creator@x.com" and pend[0]["effect"]
    assert [r["id"] for r in approvals.centre(actor=a1, company_id=company.pk, view="mine")] == [pend[0]["id"]]
    assert approvals.centre(actor=a1, company_id=company.pk, view="delegated") == []
    assert [r["id"] for r in approvals.centre(actor=si, company_id=company.pk, view="delegated")] == [pend[0]["id"]]
    assert approvals.centre(actor=si, company_id=company.pk, view="delegated")[0]["on_behalf_of"]
    assert approvals.centre(actor=creator, company_id=company.pk, view="mine") == []
    Company.objects.unscoped().filter(pk=company.pk).update(approval_escalation_hours=1)
    ApprovalRequest.objects.unscoped().update(step_started_at=timezone.now() - timedelta(hours=3))
    assert len(approvals.centre(actor=admin_user, company_id=company.pk, view="overdue")) == 1
    with pytest.raises(ValidationFailure):
        approvals.centre(actor=a1, company_id=company.pk, view="nonsense")


def test_centre_endpoint_and_history_endpoint(api_as, doc, admin_user, people, company, roles):
    creator, a1, *_ = people
    policy(admin_user, company, roles)
    workflow.request_approval(doc, actor=creator, amount=Decimal("10"))
    c = api_as(admin_user)
    assert len(c.get(f"/api/v1/approvals-centre/?company={company.pk}&view=pending").json()["results"]) == 1
    h = c.get(f"/api/v1/workflow/history/?doc_type=sample_doc&doc_id={doc.pk}").json()["results"]
    assert [x["to"] for x in h] == ["submitted", "pending_approval"]
    assert c.get("/api/v1/workflow/history/?doc_type=sample_doc").status_code == 400


# ---- 6. escalation ------------------------------------------------------------------------------------
def test_escalation_alerts_once_after_the_set_time(doc, admin_user, people, company, roles):
    from apps.core.models import Company
    creator, a1, *_ = people
    policy(admin_user, company, roles)
    workflow.request_approval(doc, actor=creator, amount=Decimal("10"))
    assert approvals.escalate_overdue() == 0  # no time set: never escalates
    Company.objects.unscoped().filter(pk=company.pk).update(approval_escalation_hours=2)
    assert approvals.escalate_overdue() == 0  # not waited long enough
    ApprovalRequest.objects.unscoped().update(step_started_at=timezone.now() - timedelta(hours=5))
    assert approvals.escalate_overdue() == 1
    assert Notification.objects.filter(user=a1, kind="approval.escalated").exists()
    assert Notification.objects.filter(user=admin_user, kind="approval.escalated").exists()
    assert approvals.escalate_overdue() == 0  # once only
    assert AuditEvent.objects.unscoped().filter(action="approval.escalated").count() == 1


# ---- 7. approved documents are locked; reopening needs approval ---------------------------------------
@pytest.fixture
def approved(doc, admin_user, people, company, roles):
    creator, a1, *_ = people
    policy(admin_user, company, roles)
    workflow.request_approval(doc, actor=creator, amount=Decimal("10"))
    approvals.decide(actor=a1, request_id=ApprovalRequest.objects.unscoped().get(doc_id=str(doc.pk)).pk, decision="approve")
    doc.refresh_from_db()
    assert doc.status == "approved"
    return doc


def test_an_approved_document_cannot_be_edited(approved):
    approved.title = "changed after approval"
    with pytest.raises(DocumentLocked):
        approved.save()
    approved.refresh_from_db()
    assert approved.title == "x"


def test_a_draft_can_still_be_edited(doc):
    doc.title = "fine"
    doc.save()


def test_reopening_needs_its_own_approval_then_makes_a_new_version(approved, admin_user, people, company, roles):
    creator, a1, a2, other = people
    with pytest.raises(Conflict):
        workflow.transition(approved, "draft", actor=creator)  # no hand route back to draft
    with pytest.raises(Conflict) as e:
        workflow.request_reopen(approved, actor=creator, amount=Decimal("10"), reason="wrong qty")
    assert e.value.code == "no_approval_policy"  # fail closed until the company sets a policy for reopening
    policy(admin_user, company, roles, doc_type="sample_doc.reopen")
    req = workflow.request_reopen(approved, actor=creator, amount=Decimal("10"), reason="wrong qty")
    approved.refresh_from_db()
    assert approved.status == "approved" and approved.version == 1  # untouched until approved
    approvals.decide(actor=a1, request_id=req.pk, decision="approve")
    approved.refresh_from_db()
    assert (approved.status, approved.version) == ("draft", 2)
    last = StatusHistory.objects.unscoped().filter(doc_type="sample_doc", doc_id=str(approved.pk)).order_by("-id").first()
    assert (last.from_status, last.to_status, last.approval_request_id) == ("approved", "draft", req.pk)
    approved.title = "corrected"
    approved.save()


def test_a_refused_reopen_leaves_the_document_approved(approved, admin_user, people, company, roles):
    creator, a1, *_ = people
    policy(admin_user, company, roles, doc_type="sample_doc.reopen")
    req = workflow.request_reopen(approved, actor=creator, amount=Decimal("10"), reason="wrong qty")
    approvals.decide(actor=a1, request_id=req.pk, decision="reject")
    approved.refresh_from_db()
    assert approved.status == "approved"


def test_reopen_requires_a_reason_and_an_approved_document(doc, people):
    with pytest.raises(ValidationFailure):
        workflow.request_reopen(doc, actor=people[0], amount=Decimal("1"), reason=" ")
    with pytest.raises(Conflict):
        workflow.request_reopen(doc, actor=people[0], amount=Decimal("1"), reason="r")
