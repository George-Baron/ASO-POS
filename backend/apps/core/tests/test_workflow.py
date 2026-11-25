"""Workflow service (doc 16 step 1): legal transitions only, history with before/after, no manual bypass."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, connection

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent, OutboxEvent, StatusHistory, WorkflowBypass
from apps.core.services import approvals, workflow
from apps.core.tests.testdocs.models import SampleDoc

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def registered():
    workflow.register("sample_doc", model=SampleDoc, permissions={"cancelled": "core.workflow.cancel"})
    yield
    workflow._registry.pop("sample_doc", None)


@pytest.fixture
def actor(make_user, roles, grant, company, branch_a):
    u = make_user("wf@x.com")
    grant(u, roles["creator"], company, branch_a)
    return u


@pytest.fixture
def doc(company, branch_a):
    return SampleDoc.objects.unscoped().create(company=company, branch=branch_a)


def history(doc):
    return list(StatusHistory.objects.unscoped().filter(doc_type="sample_doc", doc_id=str(doc.pk)))


# --- no manual bypass -----------------------------------------------------------------------------------
def test_new_documents_start_as_draft_and_cannot_start_elsewhere(company, branch_a):
    with pytest.raises(WorkflowBypass):
        SampleDoc.objects.unscoped().create(company=company, branch=branch_a, status="approved")


def test_changing_status_by_save_is_refused(doc):
    doc.status = "approved"
    with pytest.raises(WorkflowBypass):
        doc.save()
    doc.refresh_from_db()
    assert doc.status == "draft"


def test_saving_other_fields_is_still_fine(doc):
    doc.title = "renamed"
    doc.save()
    assert SampleDoc.objects.unscoped().get(pk=doc.pk).title == "renamed"


# --- transitions + history ------------------------------------------------------------------------------
def test_legal_transition_records_history_audit_and_event(doc, actor):
    workflow.transition(doc, "submitted", actor=actor, reason="ready")
    doc.refresh_from_db()
    assert doc.status == "submitted"
    (h,) = history(doc)
    assert (h.from_status, h.to_status, h.actor_id, h.reason) == ("draft", "submitted", actor.pk, "ready")
    ev = AuditEvent.objects.unscoped().get(action="sample_doc.status_changed", object_id=str(doc.pk))
    assert ev.before == {"status": "draft"} and ev.after == {"status": "submitted"}
    assert OutboxEvent.objects.filter(name=workflow.WORKFLOW_TRANSITIONED).count() == 1


def test_illegal_transition_is_refused_and_leaves_no_trace(doc, actor):
    with pytest.raises(Conflict) as exc:
        workflow.transition(doc, "completed", actor=actor)
    assert exc.value.code == "invalid_transition"
    doc.refresh_from_db()
    assert doc.status == "draft" and history(doc) == []


def test_unknown_status_is_a_validation_error(doc, actor):
    with pytest.raises(ValidationFailure):
        workflow.transition(doc, "teleported", actor=actor)


def test_approval_outcomes_cannot_be_set_by_hand(doc, actor):
    workflow.transition(doc, "submitted", actor=actor)
    for target in ("approved", "rejected", "pending_approval"):
        with pytest.raises(Conflict) as exc:
            workflow.transition(doc, target, actor=actor)
        assert exc.value.code in {"approval_only", "invalid_transition"}
    doc.refresh_from_db()
    assert doc.status == "submitted"


def test_stale_object_is_refused(doc, actor):
    other = SampleDoc.objects.unscoped().get(pk=doc.pk)
    workflow.transition(doc, "submitted", actor=actor)
    with pytest.raises(Conflict) as exc:
        workflow.transition(other, "cancelled", actor=actor)  # `other` still believes it is a draft
    assert exc.value.code == "stale_document"


def test_terminal_states_have_no_exit(doc, actor, make_user):
    admin = make_user(is_superuser=True)
    workflow.transition(doc, "cancelled", actor=admin)
    for target in workflow.ALL_STATUSES - {"cancelled"}:
        with pytest.raises(Conflict):
            workflow.transition(doc, target, actor=admin)


def test_per_status_permission_is_enforced(doc, actor, make_user):
    with pytest.raises(PermissionFailure):
        workflow.transition(doc, "cancelled", actor=actor)  # actor lacks core.workflow.cancel
    assert SampleDoc.objects.unscoped().get(pk=doc.pk).status == "draft"
    workflow.transition(doc, "cancelled", actor=make_user(is_superuser=True))


def test_fulfilment_path_with_partial_completion(doc, actor, make_user):
    admin = make_user(is_superuser=True)
    # reach approved through the engine (low-risk company list) rather than by hand
    doc.company.auto_approve_doc_types = ["sample_doc"]
    doc.company.save()
    workflow.request_approval(doc, actor=actor, amount=Decimal("10"))
    for to in ("processing", "partially_completed", "processing", "completed"):
        workflow.transition(doc, to, actor=admin)
    assert [h.to_status for h in history(doc)] == [
        "submitted", "pending_approval", "approved", "processing", "partially_completed", "processing", "completed"]


# --- registry -------------------------------------------------------------------------------------------
def test_unregistered_document_type_cannot_transition(company, branch_a, actor):
    class Other(SampleDoc):
        WORKFLOW_TYPE = "nobody_registered_me"
        class Meta:
            proxy = True
            app_label = "testdocs"

    d = Other.objects.unscoped().create(company=company, branch=branch_a)
    with pytest.raises(ValidationFailure):
        workflow.transition(d, "submitted", actor=actor)


def test_registering_twice_is_refused():
    with pytest.raises(ValidationFailure):
        workflow.register("sample_doc", model=SampleDoc)


def test_custom_graph_is_respected_and_validated():
    workflow.register("tiny", model=SampleDoc, transitions={"draft": {"submitted"}, "submitted": {"cancelled"}})
    try:
        assert workflow.allowed_next("tiny", "draft") == {"submitted"}
        assert workflow.allowed_next("tiny", "submitted") == {"cancelled"}
    finally:
        workflow._registry.pop("tiny")
    with pytest.raises(ValidationFailure):
        workflow.register("bad1", model=SampleDoc, transitions={"draft": {"flying"}})
    with pytest.raises(ValidationFailure):  # approval cannot be skipped by a document type's own graph
        workflow.register("bad2", model=SampleDoc, transitions={"draft": {"approved"}})
    with pytest.raises(ValidationFailure):
        workflow.register("bad3", model=SampleDoc, transitions={"completed": {"draft"}})  # terminal leaks


# --- approval integration -------------------------------------------------------------------------------
@pytest.fixture
def pol(admin_user, company, roles):
    return approvals.save_policy(
        actor=admin_user, policy=None,
        data={"company": company, "doc_type": "sample_doc", "name": "all", "min_amount": Decimal("0")},
        steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}])


@pytest.fixture
def approver(make_user, roles, grant, company):
    u = make_user("appr@x.com")
    grant(u, roles["approver1"], company)
    return u


def test_policy_driven_approval_moves_the_document(doc, actor, approver, pol):
    req = workflow.request_approval(doc, actor=actor, amount=Decimal("500"))
    doc.refresh_from_db()
    assert doc.status == "pending_approval" and req.status == "pending"
    approvals.decide(actor=approver, request_id=req.pk, decision="approve")
    doc.refresh_from_db()
    assert doc.status == "approved"
    last = history(doc)[-1]
    assert (last.to_status, last.actor_id, last.approval_request_id) == ("approved", approver.pk, req.pk)


def test_rejection_moves_the_document_and_it_can_be_revised(doc, actor, approver, pol):
    req = workflow.request_approval(doc, actor=actor, amount=Decimal("500"))
    approvals.decide(actor=approver, request_id=req.pk, decision="reject", comment="no")
    doc.refresh_from_db()
    assert doc.status == "rejected"
    workflow.transition(doc, "draft", actor=actor, reason="revising")
    assert SampleDoc.objects.unscoped().get(pk=doc.pk).status == "draft"


def test_cancelling_the_approval_returns_the_document_to_draft(doc, actor, pol):
    req = workflow.request_approval(doc, actor=actor, amount=Decimal("500"))
    approvals.cancel(actor=actor, request_id=req.pk)
    assert SampleDoc.objects.unscoped().get(pk=doc.pk).status == "draft"


def test_no_policy_blocks_and_the_document_stays_put(doc, actor):
    with pytest.raises(Conflict) as exc:
        workflow.request_approval(doc, actor=actor, amount=Decimal("500"))
    assert exc.value.code == "no_approval_policy"
    assert SampleDoc.objects.unscoped().get(pk=doc.pk).status == "draft"  # whole step rolled back
    assert history(doc) == []


def test_low_risk_company_list_goes_straight_to_approved(doc, actor, company):
    company.auto_approve_doc_types = ["sample_doc"]
    company.save()
    workflow.request_approval(doc, actor=actor, amount=Decimal("5"))
    assert SampleDoc.objects.unscoped().get(pk=doc.pk).status == "approved"


def test_approval_for_an_unregistered_type_is_ignored_by_the_workflow(actor, company, branch_a, pol, admin_user):
    approvals.save_policy(actor=admin_user, policy=None, steps=[{"order": 1, "approver_role": pol.steps.first().approver_role}],
                          data={"company": company, "doc_type": "elsewhere", "name": "e", "min_amount": Decimal("0")})
    req = approvals.submit(actor=actor, company=company, branch=branch_a, doc_type="elsewhere", doc_id="1",
                           amount=Decimal("1"))
    assert req.status == "pending"  # nothing blew up in the event handler


# --- history is append-only -----------------------------------------------------------------------------
def test_history_cannot_be_edited_or_deleted(doc, actor):
    workflow.transition(doc, "submitted", actor=actor)
    with pytest.raises(DatabaseError):
        StatusHistory.objects.unscoped().update(reason="tampered")
    with pytest.raises(DatabaseError), connection.cursor() as c:
        c.execute("DELETE FROM core_statushistory")


def test_history_selector_respects_branch_scope(doc, actor, make_user, roles, grant, company, branch_b):
    from apps.core.selectors import workflow as sel

    workflow.transition(doc, "submitted", actor=actor)
    elsewhere = make_user("b@x.com")
    grant(elsewhere, roles["viewer"], company, branch_b)
    assert [h.to_status for h in sel.history_for(actor, "sample_doc", doc.pk)] == ["submitted"]
    assert list(sel.history_for(elsewhere, "sample_doc", doc.pk)) == []


@pytest.mark.django_db(transaction=True)
def test_concurrent_conflicting_transitions_have_exactly_one_winner(company, branch_a, make_user):
    import threading

    from django.db import close_old_connections

    admin = make_user(is_superuser=True)
    d = SampleDoc.objects.unscoped().create(company=company, branch=branch_a)
    results, barrier = [], threading.Barrier(2)

    def go(target):
        close_old_connections()
        try:
            mine = SampleDoc.objects.unscoped().get(pk=d.pk)
            barrier.wait()
            workflow.transition(mine, target, actor=admin)
            results.append(("ok", target))
        except Conflict as e:
            results.append(("refused", e.code))
        finally:
            close_old_connections()

    threads = [threading.Thread(target=go, args=(t,)) for t in ("submitted", "cancelled")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r[0] for r in results) == ["ok", "refused"], results
    assert StatusHistory.objects.unscoped().filter(doc_id=str(d.pk)).count() == 1
    d.refresh_from_db()
    assert d.status in {"submitted", "cancelled"}


def test_queryset_update_of_status_is_refused(doc):
    with pytest.raises(WorkflowBypass):
        SampleDoc.objects.unscoped().filter(pk=doc.pk).update(status="approved")
    with pytest.raises(WorkflowBypass):
        SampleDoc.objects.unscoped().bulk_update([doc], ["status"])
    SampleDoc.objects.unscoped().filter(pk=doc.pk).update(title="ok")
