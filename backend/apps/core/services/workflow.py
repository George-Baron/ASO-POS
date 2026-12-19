"""Workflow service (doc 16, build step 1).

Every status-bearing document registers a document type with its allowed transitions. Status changes go through
``transition`` only: it locks the row, checks the edge, records history (before and after), audits at document
level and emits an event, all in one transaction. ``approved`` and ``rejected`` are reachable only through the
approval engine (``request_approval`` plus the event handlers below), so nothing can skip approval.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction

from apps.core import events
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import ApprovalRequest, Company, StatusHistory, User
from apps.core.models import workflow as wf

from . import approvals, audit, rbac

logger = logging.getLogger(__name__)

WORKFLOW_TRANSITIONED = "core.workflow_transitioned"
ALL_STATUSES = wf.ALL_STATUSES
TERMINAL = frozenset({wf.COMPLETED, wf.CANCELLED})

DEFAULT_TRANSITIONS: dict[str, frozenset[str]] = {
    wf.DRAFT: frozenset({wf.SUBMITTED, wf.CANCELLED}),
    wf.SUBMITTED: frozenset({wf.PENDING_APPROVAL, wf.CANCELLED}),
    wf.PENDING_APPROVAL: frozenset({wf.APPROVED, wf.REJECTED, wf.DRAFT}),
    wf.APPROVED: frozenset({wf.PROCESSING, wf.CANCELLED}),
    wf.REJECTED: frozenset({wf.DRAFT, wf.CANCELLED}),
    wf.PROCESSING: frozenset({wf.PARTIALLY_COMPLETED, wf.COMPLETED}),
    wf.PARTIALLY_COMPLETED: frozenset({wf.PROCESSING, wf.COMPLETED}),
}
# Edges only the approval engine may take; a caller of ``transition`` can never use them.
_APPROVAL_TARGETS = frozenset({wf.PENDING_APPROVAL, wf.APPROVED, wf.REJECTED})
_ENGINE_ONLY_EDGES = frozenset({(wf.PENDING_APPROVAL, wf.DRAFT)})


@dataclass
class DocumentType:
    name: str
    model: type
    transitions: dict[str, frozenset[str]]
    permissions: dict[str, str] = field(default_factory=dict)  # target status -> permission required


_registry: dict[str, DocumentType] = {}


def register(name: str, *, model: type, transitions: dict | None = None, permissions: dict[str, str] | None = None) -> None:
    """Register a document type. ``transitions`` defaults to the standard graph; a custom graph is validated."""
    if name in _registry:
        raise ValidationFailure(f"Document type {name!r} is already registered.", code="already_registered")
    graph = {k: frozenset(v) for k, v in (transitions if transitions is not None else DEFAULT_TRANSITIONS).items()}
    for src, targets in graph.items():
        if src not in ALL_STATUSES or not targets <= ALL_STATUSES:
            raise ValidationFailure(f"{name}: unknown status in transitions.", code="bad_transitions")
        if src in TERMINAL and targets:
            raise ValidationFailure(f"{name}: {src} is terminal and cannot have exits.", code="bad_transitions")
        for t in targets:
            if t in {wf.APPROVED, wf.REJECTED} and src != wf.PENDING_APPROVAL:
                raise ValidationFailure(f"{name}: {t} can only follow pending_approval (approval cannot be skipped).",
                                        code="bad_transitions")
            if t == wf.PENDING_APPROVAL and src != wf.SUBMITTED:
                raise ValidationFailure(f"{name}: pending_approval can only follow submitted.", code="bad_transitions")
    _registry[name] = DocumentType(name=name, model=model, transitions=graph, permissions=permissions or {})


def allowed_next(name: str, status: str) -> set[str]:
    return set(_registry[name].transitions.get(status, ()))


def _type_of(doc) -> DocumentType:
    name = getattr(doc, "WORKFLOW_TYPE", "")
    dt = _registry.get(name)
    if dt is None:
        raise ValidationFailure(f"Document type {name!r} is not registered with the workflow.", code="unregistered_type")
    return dt


def _apply(doc, to: str, *, actor, reason: str = "", approval_request_id: int | None = None, internal: bool = False, reopen: bool = False) -> None:
    dt = _type_of(doc)
    if to not in ALL_STATUSES:
        raise ValidationFailure(f"Unknown status {to!r}.", code="unknown_status")
    original = doc.status
    with transaction.atomic():
        locked = dt.model.objects.unscoped().select_for_update().get(pk=doc.pk)
        if locked.status != doc.status:
            raise Conflict(f"This document is now {locked.status}; reload it and try again.", code="stale_document")
        current = locked.status
        if not internal:
            if (current, to) == (wf.APPROVED, wf.DRAFT):
                raise Conflict("An approved document is locked. Ask for it to be reopened; that needs approval.", code="approval_only")
            if to in _APPROVAL_TARGETS:
                raise Conflict(f"{to} is set by the approval process, not by hand.", code="approval_only")
            if (current, to) in _ENGINE_ONLY_EDGES:
                raise Conflict("Cancel the pending approval request instead.", code="approval_only")
        if not (reopen and current == wf.APPROVED and to == wf.DRAFT) and to not in dt.transitions.get(current, frozenset()):
            raise Conflict(f"A {dt.name} cannot go from {current} to {to}.", code="invalid_transition",
                           extra={"from": current, "to": to, "allowed": sorted(dt.transitions.get(current, ()))})
        perm = dt.permissions.get(to)
        if perm and not internal:
            rbac.require_perm(actor, perm, doc.company_id, doc.branch_id)
        doc.status = to
        doc._workflow_ok = True
        fields = ["status"]
        if reopen:
            doc.version = (doc.version or 1) + 1
            fields.append("version")
        try:
            doc.save(update_fields=fields)
        except Exception:
            doc.status = original
            raise
        finally:
            doc._workflow_ok = False
        StatusHistory.objects.unscoped().create(
            company_id=doc.company_id, branch_id=doc.branch_id, doc_type=dt.name, doc_id=str(doc.pk),
            from_status=current, to_status=to, actor=actor, reason=reason[:500],
            approval_request_id=approval_request_id)
        audit.record(action=f"{dt.name}.status_changed", actor=actor, obj=doc, before={"status": current},
                     after={"status": to}, extra={"reason": reason[:500]} if reason else None)
        events.emit(WORKFLOW_TRANSITIONED, {
            "doc_type": dt.name, "doc_id": str(doc.pk), "company_id": doc.company_id, "branch_id": doc.branch_id,
            "from": current, "to": to})


def transition(doc, to: str, *, actor: User, reason: str = "") -> None:
    """Move ``doc`` to ``to`` if the document type allows it. The only supported way to change a status."""
    _apply(doc, to, actor=actor, reason=reason)


def request_approval(doc, *, actor: User, amount: Decimal, summary: str = "", currency: str = "NGN") -> ApprovalRequest:
    """Submit the document and open an approval request. Fails closed when no policy covers it (see approvals)."""
    dt = _type_of(doc)
    original = doc.status
    company = Company.objects.unscoped().get(pk=doc.company_id)
    branch = doc.branch
    try:
        with transaction.atomic():
            if doc.status == wf.DRAFT:
                _apply(doc, wf.SUBMITTED, actor=actor)
            if doc.status != wf.SUBMITTED:
                raise Conflict(f"A {doc.status} document cannot be sent for approval.", code="invalid_transition")
            _apply(doc, wf.PENDING_APPROVAL, actor=actor, internal=True)
            req = approvals.submit(actor=actor, company=company, branch=branch, doc_type=dt.name,
                                   doc_id=str(doc.pk), amount=Decimal(amount), summary=summary, currency=currency)
        doc.refresh_from_db(fields=["status"])  # an auto-approval already moved it on, via the event handler
        return req
    except Conflict as e:
        doc.status = original  # the transaction rolled back; keep the in-memory object truthful
        doc._loaded_status = original
        if e.code == "no_approval_policy":  # the rollback also removed the engine's own audit row
            approvals.record_blocked(actor=actor, company=company, doc_type=dt.name, doc_id=str(doc.pk), amount=Decimal(amount))
        raise
    except Exception:
        doc.status = original
        doc._loaded_status = original
        raise


REOPEN_SUFFIX = ".reopen"


def request_reopen(doc, *, actor: User, amount: Decimal, reason: str, currency: str = "NGN") -> ApprovalRequest:
    """An approved document is locked. To change it, ask for it to be reopened as a new version: that is an approval request
    of its own (document type ``<type>.reopen``), so it needs its own policy and a different approver. Until it is approved
    the document stays approved and untouched."""
    dt = _type_of(doc)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reopen an approved document.", code="reason_required")
    if doc.status != wf.APPROVED:
        raise Conflict(f"Only an approved document can be reopened; this one is {doc.status}.", code="invalid_transition")
    company = Company.objects.unscoped().get(pk=doc.company_id)
    req = approvals.submit(actor=actor, company=company, branch=doc.branch, doc_type=dt.name + REOPEN_SUFFIX,
                           doc_id=str(doc.pk), amount=Decimal(amount), summary=f"Reopen v{doc.version}: {reason.strip()[:250]}", currency=currency)
    audit.record(action=f"{dt.name}.reopen_requested", actor=actor, obj=doc, extra={"reason": reason.strip()[:500], "approval": req.reference})
    return req


# --- approval outcomes arrive as events and move the document ----------------------------------------------
def _on_approval(payload: dict, to: str) -> None:
    raw = payload.get("doc_type", "")
    if raw.endswith(REOPEN_SUFFIX):
        dt0 = _registry.get(raw[: -len(REOPEN_SUFFIX)])
        if dt0 is None or to != wf.APPROVED:
            return  # a refused or cancelled reopen leaves the document approved
        try:
            doc = dt0.model.objects.unscoped().select_for_update().get(pk=payload["doc_id"])
        except (dt0.model.DoesNotExist, ValueError):
            return
        if doc.status == wf.APPROVED:
            _apply(doc, wf.DRAFT, actor=User.objects.filter(pk=payload.get("actor_id")).first(), internal=True, reopen=True,
                   reason="Reopened by approved request", approval_request_id=payload.get("request_id"))
        return
    dt = _registry.get(raw)
    if dt is None:
        return  # an approval for something the workflow does not own
    try:
        doc = dt.model.objects.unscoped().select_for_update().get(pk=payload["doc_id"])
    except (dt.model.DoesNotExist, ValueError):
        logger.warning("approval outcome for missing %s %s", dt.name, payload.get("doc_id"))
        return
    if doc.status != wf.PENDING_APPROVAL:
        logger.warning("approval outcome for %s %s which is %s, not pending_approval", dt.name, doc.pk, doc.status)
        return
    actor = User.objects.filter(pk=payload.get("actor_id")).first()
    _apply(doc, to, actor=actor, internal=True, approval_request_id=payload.get("request_id"))


_connected = False


def connect() -> None:
    """Subscribe to approval events (idempotent). Called from ``CoreConfig.ready``."""
    global _connected
    if _connected:
        return
    events.subscribe(events.APPROVAL_APPROVED, lambda p: _on_approval(p, wf.APPROVED))
    events.subscribe(events.APPROVAL_REJECTED, lambda p: _on_approval(p, wf.REJECTED))
    events.subscribe(events.APPROVAL_CANCELLED, lambda p: _on_approval(p, wf.DRAFT))
    _connected = True
