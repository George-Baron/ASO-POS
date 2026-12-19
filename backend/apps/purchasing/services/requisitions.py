"""Requisitions: a request to buy. Replenishment suggestions can fill one in, but a requisition is never a purchase order."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F, Sum

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.services import replenishment
from apps.purchasing.models import PurchaseOrderLine, Requisition, RequisitionLine

MANAGE = "purchasing.requisition.manage"
ZERO = Decimal(0)


def on_order(branch: Branch) -> dict[int, Decimal]:
    """Base units still due on approved orders for this branch, plus units on open requisitions (so the same need is not asked for twice)."""
    out: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for r in (PurchaseOrderLine.objects.unscoped().filter(order__branch=branch, order__status="approved")
              .values("variant_id").annotate(t=Sum(F("quantity") - F("received_quantity")))):
        if r["t"] and r["t"] > 0:
            out[r["variant_id"]] += r["t"]
    for r in RequisitionLine.objects.unscoped().filter(requisition__branch=branch, requisition__status="open").values("variant_id").annotate(t=Sum("quantity")):
        out[r["variant_id"]] += r["t"]
    return dict(out)


def create(*, actor, company: Company, branch: Branch, client_key: str, lines: list[tuple[int, Decimal | str]], note: str = "", source: str = "manual") -> Requisition:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("A client key of 1 to 64 characters is required.", code="client_key_required")
    if branch.company_id != company.pk:
        raise ValidationFailure("That branch belongs to a different company.", code="branch_company_mismatch")
    if not lines:
        raise ValidationFailure("Nothing to request.", code="no_lines")
    merged: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for vid, q in lines:
        d = Decimal(str(q))
        if d <= 0:
            raise ValidationFailure("Quantities must be more than zero.", code="bad_quantity")
        merged[vid] += d
    ex = Requisition.objects.unscoped().filter(company=company, client_key=key).first()
    if ex is not None:
        return ex
    try:
        with transaction.atomic():
            r = Requisition.objects.unscoped().create(company=company, branch=branch, client_key=key, note=note[:500], source=source, created_by=actor,
                                                      reference=numbering.allocate(company=company, doc_type="requisition", branch=branch))
            RequisitionLine.objects.unscoped().bulk_create([RequisitionLine(requisition=r, variant_id=v, quantity=q) for v, q in sorted(merged.items())])
            audit.record(action="purchasing.requisition.created", actor=actor, obj=r, extra={"lines": len(merged), "source": source})
    except IntegrityError:
        return Requisition.objects.unscoped().get(company=company, client_key=key)
    return r


def from_suggestions(*, actor, company: Company, branch: Branch, client_key: str, days: int = 30, only_variants: list[int] | None = None) -> Requisition:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    sug = replenishment.suggest(actor=actor, branch=branch, days=days, incoming=on_order(branch))
    if only_variants is not None:
        sug = [s for s in sug if s["variant"] in set(only_variants)]
    if not sug:
        raise Conflict("Nothing needs ordering right now.", code="nothing_to_order")
    return create(actor=actor, company=company, branch=branch, client_key=client_key, lines=[(s["variant"], s["suggested_quantity"]) for s in sug],
                  note=f"From replenishment suggestions ({days}-day sales rate)", source="replenishment")


def cancel(*, actor, requisition: Requisition, reason: str) -> Requisition:
    rbac.require_perm(actor, MANAGE, requisition.company_id, requisition.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required.", code="reason_required")
    with transaction.atomic():
        r = Requisition.objects.unscoped().select_for_update().get(pk=requisition.pk)
        if r.status != "open":
            raise Conflict(f"Only an open requisition can be cancelled; this one is {r.status}.", code="not_open")
        r.status = "cancelled"
        r.note = f"{r.note} | cancelled: {reason.strip()}"[:500]
        with status_change(actor, reason):
            r.save(update_fields=["status", "note", "updated_at"])
        audit.record(action="purchasing.requisition.cancelled", actor=actor, obj=r)
    return r
