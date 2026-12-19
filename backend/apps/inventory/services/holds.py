"""Inspection hold and quarantine: held stock stays on hand but cannot be reserved, picked or sold.

A hold is a ``hold`` event; letting it go is a ``release`` event that carries a reason. Releasing stock worth more (at cost)
than the company's limit needs a second person who holds ``inventory.hold.approve`` and is not the person releasing.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import audit, rbac
from apps.inventory.models import InventorySettings, StockHoldEvent, StockLayer
from apps.inventory.services import availability as av

MANAGE, APPROVE = "inventory.hold.manage", "inventory.hold.approve"
ZERO = Decimal(0)
FOUR = Decimal("0.0001")
REASONS = {"inspection", "quarantine", "recall", "damage", "other"}


def hold_limit(company_id: int) -> Decimal | None:
    s = InventorySettings.objects.unscoped().filter(company_id=company_id).first()
    return s.hold_release_limit if s else None


def set_hold_limit(*, actor, company: Company, limit) -> InventorySettings:
    rbac.require_perm(actor, "inventory.setup.manage", company.pk)
    value = None
    if limit not in (None, ""):
        try:
            value = Decimal(str(limit))
        except Exception:  # noqa: BLE001
            raise ValidationFailure("The limit must be a number, or empty for no limit.", code="bad_limit") from None
        if not value.is_finite() or value < 0 or value != value.quantize(FOUR):
            raise ValidationFailure("The limit must be zero or more, with at most 4 decimals.", code="bad_limit")
    s, _ = InventorySettings.objects.unscoped().get_or_create(company=company)
    s.hold_release_limit = value
    s.save()
    audit.record(action="inventory.hold_limit.set", actor=actor, obj=s, after={"hold_release_limit": None if value is None else str(value)})
    return s


def _unit_cost(branch_id: int, variant_id: int) -> Decimal:
    layers = list(StockLayer.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id, is_debt=False, remaining__gt=0))
    total = sum((x.remaining for x in layers), ZERO)
    return (sum((x.remaining * x.unit_cost for x in layers), ZERO) / total) if total else ZERO


def place_hold(*, actor, company: Company, branch: Branch, variant_id: int, quantity, reason_code: str, batch_id: int | None = None,
               location_id: int | None = None, note: str = "", recall=None) -> StockHoldEvent:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    if branch.company_id != company.pk:
        raise ValidationFailure("That branch belongs to a different company.", code="branch_company_mismatch")
    if reason_code not in REASONS:
        raise ValidationFailure("Choose why the stock is being held.", code="bad_reason")
    q = av._qty(quantity)
    if location_id is not None and not StockLocation.objects.unscoped().filter(pk=location_id, branch=branch).exists():
        raise ValidationFailure("That location is not in this branch.", code="location_branch_mismatch")
    with transaction.atomic():
        av.lock_item(branch.pk, variant_id)
        pos = av.position(branch.pk, variant_id)
        if batch_id is not None:
            b = catalog_sel.batch_facts([batch_id]).get(batch_id)
            if b is None or b.variant_id != variant_id or b.company_id != company.pk:
                raise ValidationFailure("That batch does not belong to this item.", code="batch_mismatch")
        ceiling = pos.on_hand - pos.held
        if q > ceiling:
            raise Conflict(f"Only {ceiling:f} of this item is on hand and not already on hold.", code="hold_exceeds_stock",
                           extra={"on_hand": f"{pos.on_hand:f}", "held": f"{pos.held:f}"})
        ev = StockHoldEvent.objects.unscoped().create(
            company=company, branch=branch, hold_ref=f"H-{uuid.uuid4().hex[:10].upper()}", variant_id=variant_id, batch_id=batch_id,
            location_id=location_id, kind="hold", quantity=q, reason_code=reason_code, note=(note or "")[:500], recall=recall, created_by=actor)
        audit.record(action="inventory.hold.placed", actor=actor, obj=ev, extra={"ref": ev.hold_ref, "quantity": str(q), "reason": reason_code})
    return ev


def open_quantity(hold_ref: str, company_id: int) -> Decimal:
    net = ZERO
    for r in StockHoldEvent.objects.unscoped().filter(company_id=company_id, hold_ref=hold_ref).values("kind").annotate(q=Sum("quantity")):
        net += r["q"] if r["kind"] == "hold" else -r["q"]
    return net


def release_hold(*, actor, company: Company, hold_ref: str, reason: str, quantity=None, second_person=None) -> StockHoldEvent:
    rbac.require_perm(actor, MANAGE, company.pk)
    first = StockHoldEvent.objects.unscoped().filter(company=company, hold_ref=hold_ref, kind="hold").first()
    if first is None:
        raise ValidationFailure("There is no hold with that reference.", code="hold_not_found")
    rbac.require_perm(actor, MANAGE, company.pk, first.branch_id)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("A reason is required to release held stock.", code="reason_required")
    with transaction.atomic():
        av.lock_item(first.branch_id, first.variant_id)
        left = open_quantity(hold_ref, company.pk)
        if left <= 0:
            raise Conflict("This hold has already been released.", code="already_released")
        q = left if quantity in (None, "") else av._qty(quantity)
        if q > left:
            raise Conflict(f"Only {left:f} is still on hold under this reference.", code="release_exceeds_hold")
        value = (q * _unit_cost(first.branch_id, first.variant_id)).quantize(FOUR)
        limit = hold_limit(company.pk)
        approver = None
        if limit is not None and value > limit:
            if second_person is None or second_person.pk == actor.pk or not rbac.has_perm(second_person, APPROVE, company.pk, first.branch_id):
                raise PermissionFailure(f"Releasing stock worth {value:f} needs a second person who is allowed to approve (the limit is {limit:f}).",
                                        code="second_person_required")
            approver = second_person
        ev = StockHoldEvent.objects.unscoped().create(
            company=company, branch_id=first.branch_id, hold_ref=hold_ref, variant_id=first.variant_id, batch_id=first.batch_id, location_id=first.location_id,
            kind="release", quantity=q, reason_code=first.reason_code, note=reason[:500], recall=first.recall, value=value, created_by=actor, approved_by=approver)
        audit.record(action="inventory.hold.released", actor=actor, obj=ev, extra={"ref": hold_ref, "quantity": str(q), "value": str(value),
                                                                                 "approved_by": approver.pk if approver else None})
    return ev


def open_holds(company_id: int, branch_id: int | None = None) -> list[dict]:
    qs = StockHoldEvent.objects.unscoped().filter(company_id=company_id, kind="hold")
    if branch_id:
        qs = qs.filter(branch_id=branch_id)
    out = []
    for h in qs.select_related("variant", "batch").order_by("-id"):
        left = open_quantity(h.hold_ref, company_id)
        if left > 0:
            out.append({"hold_ref": h.hold_ref, "branch": h.branch_id, "variant": h.variant_id, "sku": h.variant.sku, "batch": h.batch.batch_number if h.batch else "",
                        "location": h.location_id, "quantity": f"{left:f}", "reason_code": h.reason_code, "note": h.note, "recall": h.recall_id})
    return out
