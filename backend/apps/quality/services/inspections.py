"""Inspection plans, inspections and the quarantine a failed inspection causes (a stock hold, so the stock cannot be sold or issued)."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.catalog.models import Variant
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.services import holds
from apps.quality.models import Inspection, InspectionPlan, NonConformance

PLAN, RECORD = "quality.plan.manage", "quality.inspection.record"
KINDS = {"pass_fail", "measure"}


def _num(v, label):
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None
    if not d.is_finite():
        raise ValidationFailure(f"{label} must be a number.", code="bad_number")
    return d


def clean_criteria(criteria) -> list[dict]:
    if not isinstance(criteria, list) or not criteria:
        raise ValidationFailure("A plan needs at least one check.", code="no_criteria")
    out, names = [], set()
    for i, c in enumerate(criteria, 1):
        name = str((c or {}).get("name", "")).strip()
        kind = (c or {}).get("kind", "pass_fail")
        if not name or name.lower() in names:
            raise ValidationFailure(f"Check {i} needs its own name.", code="bad_criteria")
        if kind not in KINDS:
            raise ValidationFailure(f"Check {i}: choose pass/fail or measure.", code="bad_criteria")
        names.add(name.lower())
        row = {"name": name, "kind": kind}
        if kind == "measure":
            lo, hi = c.get("min"), c.get("max")
            if lo in (None, "") and hi in (None, ""):
                raise ValidationFailure(f"Check {i}: a measure needs a minimum, a maximum or both (type them in; none is built in).", code="bad_criteria")
            if lo not in (None, ""):
                row["min"] = str(_num(lo, "Minimum"))
            if hi not in (None, ""):
                row["max"] = str(_num(hi, "Maximum"))
            if "min" in row and "max" in row and Decimal(row["min"]) > Decimal(row["max"]):
                raise ValidationFailure(f"Check {i}: the minimum is above the maximum.", code="bad_criteria")
        out.append(row)
    return out


def save_plan(*, actor, company: Company, code: str, name: str, criteria, source_type="goods_receipt", variant_id: int | None = None, plan: InspectionPlan | None = None,
              is_active: bool = True) -> InspectionPlan:
    rbac.require_perm(actor, PLAN, company.pk)
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code or not name:
        raise ValidationFailure("A plan needs a code and a name.", code="name_required")
    rows = clean_criteria(criteria)
    if variant_id and not Variant.objects.unscoped().filter(pk=variant_id, product__company_id=company.pk).exists():
        raise ValidationFailure("Unknown product.", code="unknown_variant")
    try:
        with transaction.atomic():
            if plan is None:
                plan = InspectionPlan.objects.unscoped().create(company=company, code=code, name=name, criteria=rows, source_type=source_type, variant_id=variant_id)
                audit.record(action="quality.plan.created", actor=actor, obj=plan, after={"code": code})
            else:
                plan = InspectionPlan.objects.unscoped().select_for_update().get(pk=plan.pk)
                plan.name, plan.criteria, plan.source_type, plan.variant_id, plan.is_active = name, rows, source_type, variant_id, is_active
                plan.save()
                audit.record(action="quality.plan.updated", actor=actor, obj=plan)
    except IntegrityError:
        raise Conflict("A plan with that code already exists.", code="duplicate_code") from None
    return plan


def open_inspection(*, actor, company: Company, branch: Branch, plan: InspectionPlan, variant_id: int, quantity, source_type: str = "", source_id: str = "",
                    batch_id: int | None = None, supplier_id: int | None = None) -> Inspection:
    rbac.require_perm(actor, RECORD, company.pk, branch.pk)
    if plan.company_id != company.pk or not plan.is_active:
        raise ValidationFailure("Choose an active plan of this company.", code="bad_plan")
    q = _num(quantity, "Quantity")
    if q <= 0:
        raise ValidationFailure("Quantity must be above zero.", code="bad_quantity")
    if not Variant.objects.unscoped().filter(pk=variant_id, product__company_id=company.pk).exists():
        raise ValidationFailure("Unknown product.", code="unknown_variant")
    key = dict(company=company, plan=plan, source_type=source_type, source_id=str(source_id), variant_id=variant_id)
    if source_id:
        ex = Inspection.objects.unscoped().filter(**key).first()
        if ex is not None:
            return ex
    with transaction.atomic():
        ins = Inspection.objects.unscoped().create(branch=branch, reference=numbering.allocate(company=company, doc_type="inspection", branch=branch), quantity=q,
                                                   batch_id=batch_id, supplier_id=supplier_id, created_by=actor, **key)
        audit.record(action="quality.inspection.opened", actor=actor, obj=ins, extra={"reference": ins.reference})
    return ins


def evaluate(plan: InspectionPlan, results: dict) -> tuple[bool, list[str]]:
    """Every check must be answered; a measure outside its limits, or a pass/fail answered 'fail', fails the inspection."""
    failed = []
    for c in plan.criteria:
        if c["name"] not in results:
            raise ValidationFailure(f"Answer the check '{c['name']}'.", code="missing_result")
        v = results[c["name"]]
        if c["kind"] == "pass_fail":
            if v not in ("pass", "fail", True, False):
                raise ValidationFailure(f"'{c['name']}' must be pass or fail.", code="bad_result")
            if v in ("fail", False):
                failed.append(c["name"])
        else:
            x = _num(v, c["name"])
            if ("min" in c and x < Decimal(c["min"])) or ("max" in c and x > Decimal(c["max"])):
                failed.append(c["name"])
    return (not failed), failed


def record_result(*, actor, inspection: Inspection, results: dict, notes: str = "", severity: str = "minor", location_id: int | None = None) -> Inspection:
    rbac.require_perm(actor, RECORD, inspection.company_id, inspection.branch_id)
    if severity not in ("minor", "major", "critical"):
        raise ValidationFailure("Choose minor, major or critical.", code="bad_severity")
    with transaction.atomic():
        ins = Inspection.objects.unscoped().select_for_update().select_related("plan", "company", "branch").get(pk=inspection.pk)
        if ins.status != "open":
            raise Conflict("This inspection already has a result.", code="already_decided")
        ok, failed = evaluate(ins.plan, results)
        with status_change(actor, "inspection result"):
            ins.results, ins.notes, ins.inspected_by, ins.decided_at = results, notes[:500], actor, timezone.now()
            ins.status = "passed" if ok else "failed"
            if not ok:
                hold = holds.place_hold(actor=actor, company=ins.company, branch=ins.branch, variant_id=ins.variant_id, quantity=ins.quantity, reason_code="inspection",
                                        batch_id=ins.batch_id, location_id=location_id, note=f"Failed inspection {ins.reference}: {', '.join(failed)}")
                ins.hold_ref = hold.hold_ref
            ins.save()
        if not ok:
            n = NonConformance.objects.unscoped().create(
                company=ins.company, branch=ins.branch, inspection=ins, variant_id=ins.variant_id, supplier_id=ins.supplier_id, severity=severity, hold_ref=ins.hold_ref,
                reference=numbering.allocate(company=ins.company, doc_type="non_conformance", branch=ins.branch), created_by=actor,
                description=f"Inspection {ins.reference} failed on: {', '.join(failed)}")
            audit.record(action="quality.ncr.opened", actor=actor, obj=n, extra={"inspection": ins.reference, "hold": ins.hold_ref})
        audit.record(action="quality.inspection.decided", actor=actor, obj=ins, extra={"status": ins.status, "failed": failed})
    return ins
