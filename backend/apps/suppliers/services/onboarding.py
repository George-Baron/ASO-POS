"""Supplier onboarding, documents, contracts, and opening receiving inspections."""
from __future__ import annotations

from datetime import date

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import Conflict, NotFound, PermissionFailure, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.core.services.status_triggers import status_change
from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine, Supplier
from apps.quality.models import InspectionPlan
from apps.quality.services import inspections
from apps.suppliers.models import SupplierContract, SupplierDocument, SupplierProfile

MANAGE, APPROVE = "suppliers.profile.manage", "suppliers.profile.approve"


def start_profile(*, actor, company: Company, supplier: Supplier, contact_person="", tax_id="", category="", notes="") -> SupplierProfile:
    rbac.require_perm(actor, MANAGE, company.pk)
    if supplier.company_id != company.pk:
        raise ValidationFailure("That supplier belongs to a different company.", code="supplier_company_mismatch")
    try:
        with transaction.atomic():
            p = SupplierProfile.objects.unscoped().create(company=company, supplier=supplier, contact_person=contact_person[:120], tax_id=tax_id[:60], category=category[:80], notes=notes[:1000])
            audit.record(action="suppliers.profile.started", actor=actor, obj=p)
    except IntegrityError:
        raise Conflict("This supplier already has a profile.", code="profile_exists") from None
    return p


def _lock(profile) -> SupplierProfile:
    return SupplierProfile.objects.unscoped().select_for_update().get(pk=profile.pk)


def add_document(*, actor, profile: SupplierProfile, doc_type: str, number="", issued_on=None, expires_on=None, document_id=None) -> SupplierDocument:
    rbac.require_perm(actor, MANAGE, profile.company_id)
    if not (doc_type or "").strip():
        raise ValidationFailure("Say what kind of document it is.", code="doc_type_required")
    if issued_on and expires_on and expires_on < issued_on:
        raise ValidationFailure("The document expires before it was issued.", code="bad_dates")
    d = SupplierDocument.objects.unscoped().create(profile=profile, doc_type=doc_type.strip()[:60], number=number[:80], issued_on=issued_on, expires_on=expires_on,
                                                    document_id=document_id, created_by=actor)
    audit.record(action="suppliers.document.added", actor=actor, obj=d)
    return d


def add_contract(*, actor, profile: SupplierProfile, reference: str, start_date: date, end_date=None, terms="", value=None, document_id=None) -> SupplierContract:
    rbac.require_perm(actor, MANAGE, profile.company_id)
    if not (reference or "").strip():
        raise ValidationFailure("A contract needs a reference.", code="reference_required")
    if end_date and end_date < start_date:
        raise ValidationFailure("The contract ends before it starts.", code="bad_dates")
    try:
        with transaction.atomic():
            c = SupplierContract.objects.unscoped().create(profile=profile, reference=reference.strip()[:60], start_date=start_date, end_date=end_date, terms=terms[:1000],
                                                            value=value, document_id=document_id, created_by=actor)
            audit.record(action="suppliers.contract.added", actor=actor, obj=c)
    except IntegrityError:
        raise Conflict("That contract reference is already used for this supplier.", code="duplicate_reference") from None
    return c


def submit(*, actor, profile: SupplierProfile) -> SupplierProfile:
    rbac.require_perm(actor, MANAGE, profile.company_id)
    with transaction.atomic():
        p = _lock(profile)
        if p.status not in ("draft", "suspended"):
            raise Conflict("Only a draft profile can be submitted.", code="bad_state")
        if not SupplierDocument.objects.unscoped().filter(profile=p).exists():
            raise Conflict("Add at least one document before submitting.", code="documents_required")
        with status_change(actor, "submitted"):
            p.status, p.submitted_by = "submitted", actor
            p.save()
        audit.record(action="suppliers.profile.submitted", actor=actor, obj=p)
    return p


def approve(*, actor, profile: SupplierProfile) -> SupplierProfile:
    rbac.require_perm(actor, APPROVE, profile.company_id)
    with transaction.atomic():
        p = _lock(profile)
        if p.status != "submitted":
            raise Conflict("Only a submitted profile can be approved.", code="bad_state")
        if p.submitted_by_id == actor.pk:
            raise PermissionFailure("Someone other than the person who submitted the supplier must approve it.", code="approver_must_differ")
        with status_change(actor, "approved"):
            p.status, p.approved_by, p.approved_at, p.suspended_reason = "approved", actor, timezone.now(), ""
            p.save()
        audit.record(action="suppliers.profile.approved", actor=actor, obj=p)
    return p


def suspend(*, actor, profile: SupplierProfile, reason: str) -> SupplierProfile:
    rbac.require_perm(actor, APPROVE, profile.company_id)
    if not (reason or "").strip():
        raise ValidationFailure("Say why the supplier is suspended.", code="reason_required")
    with transaction.atomic():
        p = _lock(profile)
        if p.status != "approved":
            raise Conflict("Only an approved supplier can be suspended.", code="bad_state")
        with status_change(actor, reason):
            p.status, p.suspended_reason = "suspended", reason.strip()[:500]
            p.save()
        audit.record(action="suppliers.profile.suspended", actor=actor, obj=p, extra={"reason": reason[:200]})
    return p


def inspect_receipt(*, actor, receipt_id: int, plan: InspectionPlan) -> list:
    """Open one inspection per line of a goods receipt, against this supplier. Safe to repeat: the same receipt line gives the same inspection."""
    r = GoodsReceipt.objects.for_user(actor).select_related("company", "branch").filter(pk=receipt_id).first()
    if r is None:
        raise NotFound("Unknown goods receipt.")
    out = []
    for ln in GoodsReceiptLine.objects.unscoped().filter(receipt=r).order_by("line_no"):
        out.append(inspections.open_inspection(actor=actor, company=r.company, branch=r.branch, plan=plan, variant_id=ln.variant_id, quantity=ln.quantity,
                                               source_type="goods_receipt", source_id=str(r.pk), batch_id=ln.batch_id, supplier_id=r.supplier_id))
    return out
