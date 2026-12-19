"""Non-conformances and corrective actions. Releasing quarantined stock as-is needs a second person; scrap and returns leave the stock held until the normal documents move it."""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.services import holds
from apps.quality.models import CorrectiveAction, NonConformance

MANAGE, CONCESSION, CAPA, VERIFY = "quality.ncr.manage", "quality.ncr.concession", "quality.capa.manage", "quality.capa.verify"
DISPOSITIONS = {"use_as_is", "rework", "scrap", "return_to_supplier"}


def raise_ncr(*, actor, company: Company, branch, description: str, severity="minor", variant_id=None, supplier_id=None) -> NonConformance:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    if not (description or "").strip():
        raise ValidationFailure("Say what went wrong.", code="description_required")
    if severity not in ("minor", "major", "critical"):
        raise ValidationFailure("Choose minor, major or critical.", code="bad_severity")
    with transaction.atomic():
        n = NonConformance.objects.unscoped().create(company=company, branch=branch, description=description.strip()[:1000], severity=severity, variant_id=variant_id,
                                                      supplier_id=supplier_id, created_by=actor,
                                                      reference=numbering.allocate(company=company, doc_type="non_conformance", branch=branch))
        audit.record(action="quality.ncr.opened", actor=actor, obj=n)
    return n


def add_action(*, actor, ncr: NonConformance, description: str, owner_name: str = "", due_date=None) -> CorrectiveAction:
    rbac.require_perm(actor, CAPA, ncr.company_id, ncr.branch_id)
    if ncr.status != "open":
        raise Conflict("This non-conformance is closed.", code="ncr_closed")
    if not (description or "").strip():
        raise ValidationFailure("Say what will be done.", code="description_required")
    a = CorrectiveAction.objects.unscoped().create(ncr=ncr, description=description.strip()[:500], owner_name=owner_name[:120], due_date=due_date, created_by=actor)
    audit.record(action="quality.capa.added", actor=actor, obj=a)
    return a


def complete_action(*, actor, action: CorrectiveAction) -> CorrectiveAction:
    rbac.require_perm(actor, CAPA, action.ncr.company_id, action.ncr.branch_id)
    with transaction.atomic():
        a = CorrectiveAction.objects.unscoped().select_for_update().select_related("ncr").get(pk=action.pk)
        if a.status != "open":
            raise Conflict("This action is already done.", code="not_open")
        a.status, a.done_by = "done", actor
        a.save()
        audit.record(action="quality.capa.done", actor=actor, obj=a)
    return a


def verify_action(*, actor, action: CorrectiveAction) -> CorrectiveAction:
    rbac.require_perm(actor, VERIFY, action.ncr.company_id, action.ncr.branch_id)
    with transaction.atomic():
        a = CorrectiveAction.objects.unscoped().select_for_update().select_related("ncr").get(pk=action.pk)
        if a.status != "done":
            raise Conflict("Only a finished action can be verified.", code="not_done")
        if a.done_by_id == actor.pk:
            raise PermissionFailure("Someone other than the person who did the action must verify it.", code="verifier_must_differ")
        a.status, a.verified_by = "verified", actor
        a.save()
        audit.record(action="quality.capa.verified", actor=actor, obj=a)
    return a


def close_ncr(*, actor, ncr: NonConformance, disposition: str, note: str = "") -> NonConformance:
    rbac.require_perm(actor, MANAGE, ncr.company_id, ncr.branch_id)
    if disposition not in DISPOSITIONS:
        raise ValidationFailure("Choose what happens to the stock.", code="bad_disposition")
    with transaction.atomic():
        n = NonConformance.objects.unscoped().select_for_update(of=("self",)).select_related("company", "inspection").get(pk=ncr.pk)
        if n.status != "open":
            raise Conflict("This non-conformance is already closed.", code="already_closed")
        acts = CorrectiveAction.objects.unscoped().filter(ncr=n)
        if n.severity in ("major", "critical") and (not acts.exists() or acts.exclude(status="verified").exists()):
            raise Conflict("A major or critical non-conformance needs at least one corrective action, all verified, before it closes.", code="actions_not_verified")
        if disposition in ("use_as_is", "rework") and n.hold_ref:
            if disposition == "use_as_is":
                rbac.require_perm(actor, CONCESSION, n.company_id, n.branch_id)
                if n.inspection_id and n.inspection.inspected_by_id == actor.pk:
                    raise PermissionFailure("The inspector who failed the stock cannot also accept it as it is.", code="second_person_required")
            if holds.open_quantity(n.hold_ref, n.company_id) > 0:
                holds.release_hold(actor=actor, company=n.company, hold_ref=n.hold_ref, reason=f"{n.reference}: {disposition}. {note}".strip())
        with status_change(actor, f"closed: {disposition}"):
            n.status, n.disposition, n.closed_by, n.closed_at = "closed", disposition, actor, timezone.now()
            n.save()
        audit.record(action="quality.ncr.closed", actor=actor, obj=n, extra={"disposition": disposition, "note": note[:200]})
    return n
