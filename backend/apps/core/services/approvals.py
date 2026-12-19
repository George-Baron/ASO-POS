"""Approval engine (architecture §4.2).

Documents reach ``approved`` only through this engine. A policy applies to a (company, doc_type)
when the amount falls in [min_amount, max_amount). Steps run in order; each step is decided by a
holder of the step's approver role within the request's scope. Separation of duties is enforced
here: creator != approver, poster != approver, and (optionally) one person cannot decide two steps.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core import events
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import (
    ApprovalDecision,
    ApprovalDelegation,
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


def active_delegations(company_id: int, *, delegate=None, delegator=None):
    now = timezone.now()
    qs = ApprovalDelegation.objects.unscoped().filter(company_id=company_id, revoked_at__isnull=True, starts_at__lte=now, ends_at__gt=now,
                                                      delegator__is_active=True, delegate__is_active=True)
    if delegate is not None:
        qs = qs.filter(delegate=delegate)
    if delegator is not None:
        qs = qs.filter(delegator=delegator)
    return qs


def _blocked_by_sod(request: ApprovalRequest, user_id: int) -> bool:
    policy = request.policy
    return bool((policy.creator_cannot_approve and user_id == request.requested_by_id)
                or (policy.poster_cannot_approve and request.poster_id and user_id == request.poster_id))


def eligible_approvers(request: ApprovalRequest, step: ApprovalPolicyStep) -> list[tuple[User, User | None]]:
    """People who could decide this step right now: (approver, on_behalf_of). Role holders first, then people holding an
    active delegation from a role holder. Anyone the separation-of-duties rules exclude is left out."""
    out: list[tuple[User, User | None]] = []
    seen: set[int] = set()
    holders = _approvers_for(request, step.approver_role)
    for u in holders:
        if not _blocked_by_sod(request, u.pk) and u.pk not in seen:
            out.append((u, None))
            seen.add(u.pk)
    for d in active_delegations(request.company_id).filter(delegator__in=holders).select_related("delegate", "delegator"):
        # a delegate cannot approve what the delegator created, nor what they created themselves
        if _blocked_by_sod(request, d.delegator_id) or _blocked_by_sod(request, d.delegate_id) or d.delegate_id in seen:
            continue
        out.append((d.delegate, d.delegator))
        seen.add(d.delegate_id)
    return out


def _administrators(company_id: int) -> list[User]:
    ids = {a.user_id for a in RoleAssignment.objects.unscoped().filter(company_id=company_id, user__is_active=True).select_related("role")
           if any(p == "*" or p == "core.approvalpolicy.manage" for p in a.role.permissions)}
    return list(User.objects.filter(pk__in=ids)) or list(User.objects.filter(is_superuser=True, is_active=True))


def _notify_step(request: ApprovalRequest, step: ApprovalPolicyStep) -> None:
    people = eligible_approvers(request, step)
    if not people:
        # Fail closed: the document stays pending, and the people who can fix the set-up are told.
        audit.record(action="approval.no_approver", actor=None, obj=request, extra={"step": step.order, "role": step.approver_role.name})
        for admin in _administrators(request.company_id):
            notifications.notify(user=admin, title=f"No approver available: {request.reference}",
                                 body=f"{request.doc_type} {request.doc_id} is waiting at step {step.order} ({step.approver_role.name}) "
                                      "but nobody can approve it. Assign the role to someone other than the requester.",
                                 link=f"/approvals/{request.pk}", kind="approval.no_approver")
        return
    for user, on_behalf in people:
        notifications.notify(
            user=user,
            title=f"Approval needed: {request.reference}",
            body=f"{request.doc_type} {request.doc_id} for {request.amount} {request.currency} "
                 f"(step {step.order}{': ' + step.name if step.name else ''})" + (f", on behalf of {on_behalf.email}" if on_behalf else ""),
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
    req.step_started_at = timezone.now()
    req.save(update_fields=["current_step", "step_started_at", "updated_at"])
    audit.record(action="approval.submit", actor=actor, obj=req, after=audit.snapshot(req))
    _notify_step(req, first)
    events.emit(events.APPROVAL_REQUESTED, payload)
    return req


def _check_can_decide(actor: User, req: ApprovalRequest, step: ApprovalPolicyStep) -> User | None:
    """Returns the person the actor decides on behalf of (None when deciding in their own right)."""
    policy = req.policy
    branch_id = req.branch_id
    scope_q = Q(branch__isnull=True)
    if branch_id:
        scope_q |= Q(branch_id=branch_id)
    holds_role = actor.is_superuser or RoleAssignment.objects.unscoped().filter(
        scope_q, user=actor, role=step.approver_role, company_id=req.company_id).exists()
    on_behalf: User | None = None
    if not holds_role:
        for d in active_delegations(req.company_id, delegate=actor).select_related("delegator"):
            if RoleAssignment.objects.unscoped().filter(scope_q, user=d.delegator, role=step.approver_role, company_id=req.company_id).exists():
                if _blocked_by_sod(req, d.delegator_id):
                    raise PermissionFailure("Separation of duties: a delegate cannot approve what the person they cover for created.", code="sod_delegator")
                on_behalf = d.delegator
                break
        if on_behalf is None:
            if not rbac.has_perm(actor, "core.approval.decide", req.company_id, branch_id):
                raise PermissionFailure("You do not have permission to decide approvals here.")
            raise PermissionFailure(f"This step must be decided by a holder of the {step.approver_role.name} role.")
    elif not rbac.has_perm(actor, "core.approval.decide", req.company_id, branch_id):
        raise PermissionFailure("You do not have permission to decide approvals here.")
    if policy.creator_cannot_approve and actor.pk == req.requested_by_id:
        raise PermissionFailure("Separation of duties: the creator cannot approve their own request.",
                                code="sod_creator")
    if policy.poster_cannot_approve and req.poster_id and actor.pk == req.poster_id:
        raise PermissionFailure("Separation of duties: the poster cannot approve.", code="sod_poster")
    if policy.distinct_approvers and req.decisions.filter(decided_by=actor, decision="approve").exists():
        raise PermissionFailure("Separation of duties: one person cannot approve two steps of the same request.",
                                code="sod_distinct")
    return on_behalf


@transaction.atomic
def decide(*, actor: User, request_id: int, decision: str, comment: str = "") -> ApprovalRequest:
    if decision not in {"approve", "reject"}:
        raise ValidationFailure("decision must be 'approve' or 'reject'.")
    req = ApprovalRequest.objects.unscoped().select_for_update(of=("self",)).select_related("policy", "company").get(pk=request_id)
    if req.status != ApprovalRequest.PENDING:
        raise Conflict(f"Request is already {req.status}.", code="not_pending")
    step = req.policy.steps.select_related("approver_role").get(order=req.current_step)
    on_behalf = _check_can_decide(actor, req, step)
    before = audit.snapshot(req)
    ApprovalDecision.objects.create(request=req, step_order=step.order, decided_by=actor, on_behalf_of=on_behalf,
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
            req.step_started_at, req.escalated_at = timezone.now(), None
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


# --- delegation ---------------------------------------------------------------
MAX_DELEGATION_DAYS = 90


@transaction.atomic
def delegate(*, actor: User, company: Company, delegate_to: User, ends_at, reason: str, starts_at=None) -> ApprovalDelegation:
    """Lend your approving authority to a colleague until ``ends_at`` (at most 90 days). It ends by itself."""
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required.", code="reason_required")
    now = timezone.now()
    starts_at = starts_at or now
    if ends_at <= starts_at or ends_at <= now:
        raise ValidationFailure("The end date must be in the future.", code="bad_dates")
    if ends_at > now + timedelta(days=MAX_DELEGATION_DAYS):
        raise ValidationFailure("A delegation cannot run longer than 90 days.", code="too_long")
    if delegate_to.pk == actor.pk or not delegate_to.is_active:
        raise ValidationFailure("Choose another active person.", code="bad_delegate")
    rbac.require_perm(actor, "core.approval.decide", company.pk)
    d = ApprovalDelegation.objects.unscoped().create(company=company, delegator=actor, delegate=delegate_to, starts_at=starts_at, ends_at=ends_at, reason=reason.strip()[:300])
    audit.record(action="approval.delegate", actor=actor, obj=d, after=audit.snapshot(d))
    notifications.notify(user=delegate_to, title="You can approve on someone's behalf",
                         body=f"{actor.email} has delegated approvals to you until {ends_at:%Y-%m-%d %H:%M}.", link="/approvals", kind="approval.delegated")
    return d


@transaction.atomic
def revoke_delegation(*, actor: User, delegation: ApprovalDelegation) -> ApprovalDelegation:
    if delegation.delegator_id != actor.pk and not rbac.has_perm(actor, "core.approvalpolicy.manage", delegation.company_id):
        raise PermissionFailure("Only the person who delegated, or a policy manager, can end a delegation.")
    delegation.revoked_at = timezone.now()
    delegation.save(update_fields=["revoked_at", "updated_at"])
    audit.record(action="approval.delegation_revoked", actor=actor, obj=delegation)
    return delegation


# --- escalation ---------------------------------------------------------------
def escalate_overdue(*, now=None) -> int:
    """Alert, once, about every pending request that has waited longer than its company allows. In-app only."""
    now = now or timezone.now()
    done = 0
    for company in Company.objects.unscoped().filter(approval_escalation_hours__isnull=False, is_active=True):
        limit = now - timedelta(hours=company.approval_escalation_hours)
        for req in ApprovalRequest.objects.unscoped().select_related("policy").filter(company=company, status=ApprovalRequest.PENDING, escalated_at__isnull=True,
                                                                                         step_started_at__lt=limit):
            step = req.policy.steps.select_related("approver_role").filter(order=req.current_step).first()
            if step is None:
                continue
            targets = {u.pk: u for u, _ in eligible_approvers(req, step)}
            for a in _administrators(company.pk):
                targets.setdefault(a.pk, a)
            for u in targets.values():
                notifications.notify(user=u, title=f"Overdue approval: {req.reference}",
                                     body=f"{req.doc_type} {req.doc_id} has waited more than {company.approval_escalation_hours} hours at step {req.current_step}.",
                                     link=f"/approvals/{req.pk}", kind="approval.escalated")
            req.escalated_at = now
            req.save(update_fields=["escalated_at", "updated_at"])
            audit.record(action="approval.escalated", actor=None, obj=req)
            done += 1
    return done


# --- the approvals centre ------------------------------------------------------
EFFECTS = {
    "stock_adjustment": "Stock on hand changes by the lines of this adjustment and the books are adjusted.",
    "stock_adjustment.reopen": "The approved adjustment goes back to draft as a new version so it can be corrected, and needs approval again.",
    "purchase_order": "The order may be sent to the supplier and goods may be received against it.",
    "purchase_order.reopen": "The approved order goes back to draft as a new version so it can be corrected, and needs approval again.",
    "price_list": "These prices become usable at the till and in the shop from their start date.",
    "price_list.reopen": "The approved price list goes back to draft as a new version so it can be corrected, and needs approval again.",
    "sale_return": "The customer is refunded and the goods go back into stock.",
    "sale_return.reopen": "The approved return goes back to draft as a new version so it can be corrected, and needs approval again.",
}


def effect_of(doc_type: str) -> str:
    return EFFECTS.get(doc_type, f"The {doc_type.replace('_', ' ').replace('.', ' ')} may go ahead.")


def centre(*, actor: User, company_id: int, view: str = "pending", now=None) -> list[dict]:
    """Rows for the approvals centre. ``view``: pending (all waiting in your scope), mine (you can decide now in your own right),
    delegated (you can decide only because someone delegated to you), overdue (waiting longer than the company allows)."""
    if view not in {"pending", "mine", "delegated", "overdue"}:
        raise ValidationFailure("Unknown view.", code="bad_view")
    rbac.require_perm(actor, "core.approval.view", company_id)
    now = now or timezone.now()
    company = Company.objects.unscoped().get(pk=company_id)
    hours = company.approval_escalation_hours
    out = []
    qs = (ApprovalRequest.objects.for_user(actor).filter(company_id=company_id, status=ApprovalRequest.PENDING)
          .select_related("policy", "requested_by", "branch").order_by("created_at")[:300])
    for r in qs:
        step = r.policy.steps.select_related("approver_role").filter(order=r.current_step).first() if r.policy_id else None
        via, can = None, False
        if step is not None:
            try:
                via = _check_can_decide(actor, r, step)
                can = True
            except PermissionFailure:
                can = False
        waited = (now - (r.step_started_at or r.created_at)).total_seconds() / 3600
        overdue = bool(hours is not None and waited > hours)
        if view == "mine" and not (can and via is None):
            continue
        if view == "delegated" and not (can and via is not None):
            continue
        if view == "overdue" and not overdue:
            continue
        out.append({"id": r.pk, "reference": r.reference, "doc_type": r.doc_type, "doc_id": r.doc_id, "summary": r.summary, "amount": f"{r.amount:f}",
                    "currency": r.currency, "requested_by": r.requested_by.email, "branch": r.branch.name if r.branch else None,
                    "step": r.current_step, "step_name": (step.name or step.approver_role.name) if step else "", "waiting_hours": round(waited, 1),
                    "overdue": overdue, "escalated": r.escalated_at is not None, "can_decide": can, "on_behalf_of": via.email if via else None,
                    "effect": effect_of(r.doc_type), "created_at": r.created_at.isoformat(),
                    "no_approver": step is not None and not eligible_approvers(r, step)})
    return out
