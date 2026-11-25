"""Approval engine (architecture §4.2).

Documents reach ``approved`` only through this engine. A policy applies to a (company, doc_type)
when the amount falls in [min_amount, max_amount). Steps run in order; each step is decided by a
holder of the step's approver role within the request's scope. Separation of duties is enforced
here: creator != approver, poster != approver, and (optionally) one person cannot decide two steps.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core import events
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import (
    ApprovalDecision,
    ApprovalPolicy,
    ApprovalPolicyStep,
    ApprovalRequest,
    Branch,
    Company,
    Role,
    RoleAssignment,
    User,
)

from . import audit, notifications, numbering, rbac


# --- policies ---------------------------------------------------------------
@transaction.atomic
def save_policy(*, actor: User, policy: ApprovalPolicy | None, data: dict, steps: list[dict] | None) -> ApprovalPolicy:
    company = data.get("company") or (policy.company if policy else None)
    if company is None:
        raise ValidationFailure("company is required")
    rbac.require_perm(actor, "core.approvalpolicy.manage", company.pk)
    before = audit.snapshot(policy) if policy else None
    old_steps = (
        list(policy.steps.values("order", "name", "approver_role_id")) if policy else None
    )
    policy = policy or ApprovalPolicy()
    for k, v in data.items():
        setattr(policy, k, v)
    policy.save()
    if steps is not None:
        if not steps:
            raise ValidationFailure("A policy needs at least one approval step.")
        orders = [s["order"] for s in steps]
        if len(set(orders)) != len(orders):
            raise ValidationFailure("Step orders must be unique.")
        policy.steps.all().delete()
        for s in sorted(steps, key=lambda s: s["order"]):
            ApprovalPolicyStep.objects.create(
                policy=policy, order=s["order"], name=s.get("name", ""), approver_role=s["approver_role"]
            )
    after = audit.snapshot(policy)
    after["steps"] = list(policy.steps.values("order", "name", "approver_role_id"))
    if before is not None:
        before["steps"] = old_steps
    audit.record(
        action="approvalpolicy.update" if before else "approvalpolicy.create",
        actor=actor, obj=policy, before=before, after=after,
    )
    return policy


def find_policy(company_id: int, doc_type: str, amount: Decimal) -> ApprovalPolicy | None:
    return (
        ApprovalPolicy.objects.unscoped()
        .filter(company_id=company_id, doc_type=doc_type, is_active=True, min_amount__lte=amount)
        .filter(Q(max_amount__isnull=True) | Q(max_amount__gt=amount))
        .order_by("-min_amount", "-id")
        .first()
    )


# --- requests ---------------------------------------------------------------
def _approvers_for(request: ApprovalRequest, role: Role) -> list[User]:
    """Active users holding ``role`` in a scope covering the request."""
    scope_q = Q(branch__isnull=True)
    if request.branch_id:
        scope_q |= Q(branch_id=request.branch_id)
    ids = (
        RoleAssignment.objects.unscoped()
        .filter(scope_q, role=role, company_id=request.company_id, user__is_active=True)
        .values_list("user_id", flat=True)
    )
    return list(User.objects.filter(pk__in=set(ids)))


def _notify_step(request: ApprovalRequest, step: ApprovalPolicyStep) -> None:
    policy = request.policy
    for user in _approvers_for(request, step.approver_role):
        if policy.creator_cannot_approve and user.pk == request.requested_by_id:
            continue
        if policy.poster_cannot_approve and request.poster_id and user.pk == request.poster_id:
            continue
        notifications.notify(
            user=user,
            title=f"Approval needed: {request.reference}",
            body=f"{request.doc_type} {request.doc_id} for {request.amount} {request.currency} "
                 f"(step {step.order}{': ' + step.name if step.name else ''})",
            link=f"/approvals/{request.pk}",
            kind="approval.requested",
        )


def submit(**kwargs) -> ApprovalRequest:
    """Submit a document for approval. Fails closed: no matching policy blocks unless the company has listed the
    document type as low-risk. The block is audited in its own transaction so it survives the refusal."""
    try:
        return _submit(**kwargs)
    except _NoPolicy as e:
        record_blocked(actor=kwargs["actor"], company=kwargs["company"], doc_type=kwargs["doc_type"],
                       doc_id=str(kwargs["doc_id"]), amount=kwargs["amount"])
        raise Conflict(
            f"No approval policy covers a {kwargs['doc_type']} of this amount, so it cannot be submitted. "
            "Ask an administrator to configure an approval policy.", code="no_approval_policy",
        ) from e


class _NoPolicy(Exception):
    pass


def record_blocked(*, actor, company, doc_type: str, doc_id: str, amount) -> None:
    audit.record(action="approval.blocked_no_policy", actor=actor, obj=company,
                 extra={"doc_type": doc_type, "doc_id": doc_id, "amount": str(amount)})


@transaction.atomic
def _submit(
    *,
    actor: User,
    company: Company,
    doc_type: str,
    doc_id: str,
    amount: Decimal,
    branch: Branch | None = None,
    poster: User | None = None,
    currency: str = "NGN",
    summary: str = "",
) -> ApprovalRequest:
    if branch is not None and branch.company_id != company.pk:
        raise ValidationFailure("Branch does not belong to the company.")
    rbac.require_perm(actor, "core.approval.create", company.pk, branch.pk if branch else None)
    amount = Decimal(amount)
    if ApprovalRequest.objects.unscoped().filter(
        company=company, doc_type=doc_type, doc_id=str(doc_id), status=ApprovalRequest.PENDING
    ).exists():
        raise Conflict("This document already has a pending approval request.", code="already_pending")

    policy = find_policy(company.pk, doc_type, amount)
    if policy is None and doc_type not in (company.auto_approve_doc_types or []):
        raise _NoPolicy()
    reference = numbering.allocate(company=company, doc_type="approval", branch=branch)
    req = ApprovalRequest.objects.unscoped().create(
        reference=reference, company=company, branch=branch, policy=policy, doc_type=doc_type,
        doc_id=str(doc_id), summary=summary, amount=amount, currency=currency,
        requested_by=actor, poster=poster,
    )
    payload = {"request_id": req.pk, "company_id": company.pk, "branch_id": branch.pk if branch else None,
               "doc_type": doc_type, "doc_id": str(doc_id), "actor_id": actor.pk}
    if policy is None:
        req.status = ApprovalRequest.APPROVED
        req.decided_at = timezone.now()
        req.save(update_fields=["status", "decided_at", "updated_at"])
        audit.record(action="approval.auto_approved", actor=actor, obj=req,
                     extra={"reason": "no policy applies; document type is listed as low-risk by the company"}, after=audit.snapshot(req))
        events.emit(events.APPROVAL_APPROVED, payload)
        return req

    first = policy.steps.first()
    if first is None:
        raise ValidationFailure("The matching approval policy has no steps.", code="policy_without_steps")
    req.current_step = first.order
    req.save(update_fields=["current_step", "updated_at"])
    audit.record(action="approval.submit", actor=actor, obj=req, after=audit.snapshot(req))
    _notify_step(req, first)
    events.emit(events.APPROVAL_REQUESTED, payload)
    return req


def _check_can_decide(actor: User, req: ApprovalRequest, step: ApprovalPolicyStep) -> None:
    policy = req.policy
    branch_id = req.branch_id
    if not rbac.has_perm(actor, "core.approval.decide", req.company_id, branch_id):
        raise PermissionFailure("You do not have permission to decide approvals here.")
    if not actor.is_superuser:
        scope_q = Q(branch__isnull=True)
        if branch_id:
            scope_q |= Q(branch_id=branch_id)
        holds_role = RoleAssignment.objects.unscoped().filter(
            scope_q, user=actor, role=step.approver_role, company_id=req.company_id
        ).exists()
        if not holds_role:
            raise PermissionFailure(f"This step must be decided by a holder of the {step.approver_role.name} role.")
    if policy.creator_cannot_approve and actor.pk == req.requested_by_id:
        raise PermissionFailure("Separation of duties: the creator cannot approve their own request.",
                                code="sod_creator")
    if policy.poster_cannot_approve and req.poster_id and actor.pk == req.poster_id:
        raise PermissionFailure("Separation of duties: the poster cannot approve.", code="sod_poster")
    if policy.distinct_approvers and req.decisions.filter(decided_by=actor, decision="approve").exists():
        raise PermissionFailure("Separation of duties: one person cannot approve two steps of the same request.",
                                code="sod_distinct")


@transaction.atomic
def decide(*, actor: User, request_id: int, decision: str, comment: str = "") -> ApprovalRequest:
    if decision not in {"approve", "reject"}:
        raise ValidationFailure("decision must be 'approve' or 'reject'.")
    req = ApprovalRequest.objects.unscoped().select_for_update(of=("self",)).select_related("policy", "company").get(pk=request_id)
    if req.status != ApprovalRequest.PENDING:
        raise Conflict(f"Request is already {req.status}.", code="not_pending")
    step = req.policy.steps.select_related("approver_role").get(order=req.current_step)
    _check_can_decide(actor, req, step)
    before = audit.snapshot(req)
    ApprovalDecision.objects.create(request=req, step_order=step.order, decided_by=actor,
                                    decision=decision, comment=comment[:500])
    payload = {"request_id": req.pk, "company_id": req.company_id, "branch_id": req.branch_id,
               "doc_type": req.doc_type, "doc_id": req.doc_id, "actor_id": actor.pk}
    if decision == "reject":
        req.status, req.decided_at, req.current_step = ApprovalRequest.REJECTED, timezone.now(), None
        action, event, title = "approval.reject", events.APPROVAL_REJECTED, f"Rejected: {req.reference}"
    else:
        nxt = req.policy.steps.filter(order__gt=step.order).first()
        if nxt is None:
            req.status, req.decided_at, req.current_step = ApprovalRequest.APPROVED, timezone.now(), None
            action, event, title = "approval.approve", events.APPROVAL_APPROVED, f"Approved: {req.reference}"
        else:
            req.current_step = nxt.order
            action, event, title = "approval.approve_step", None, ""
    req.save()
    audit.record(action=action, actor=actor, obj=req, before=before, after=audit.snapshot(req),
                 extra={"step": step.order, "comment": comment[:500]})
    if event:
        notifications.notify(user=req.requested_by, title=title, body=comment[:500],
                             link=f"/approvals/{req.pk}", kind=action)
        events.emit(event, payload)
    else:
        _notify_step(req, nxt)
    return req


@transaction.atomic
def cancel(*, actor: User, request_id: int) -> ApprovalRequest:
    req = ApprovalRequest.objects.unscoped().select_for_update().get(pk=request_id)
    if req.status != ApprovalRequest.PENDING:
        raise Conflict(f"Request is already {req.status}.", code="not_pending")
    if req.requested_by_id != actor.pk and not rbac.has_perm(actor, "core.approvalpolicy.manage", req.company_id):
        raise PermissionFailure("Only the requester or a policy manager can cancel.")
    before = audit.snapshot(req)
    req.status, req.decided_at, req.current_step = ApprovalRequest.CANCELLED, timezone.now(), None
    req.save()
    audit.record(action="approval.cancel", actor=actor, obj=req, before=before, after=audit.snapshot(req))
    events.emit(events.APPROVAL_CANCELLED, {"request_id": req.pk, "company_id": req.company_id,
                                            "doc_type": req.doc_type, "doc_id": req.doc_id,
                                            "actor_id": actor.pk})
    return req
