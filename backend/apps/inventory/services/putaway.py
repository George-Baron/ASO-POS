"""Putaway rules and suggestions. A rule says an item goes in a bin, optionally with a limit on how much of it the bin holds.
A suggestion fills the rules in priority order, never past a bin's limit, and says how much it could not place."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import audit, rbac
from apps.inventory.models import PutawayRule, StockQuant

MANAGE, VIEW = "inventory.putaway.manage", "inventory.putaway.view"
FOUR, ZERO = Decimal("0.0001"), Decimal(0)


def _qty(value, label: str, *, allow_blank=False) -> Decimal | None:
    if allow_blank and value in (None, ""):
        return None
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_quantity") from None
    if not d.is_finite() or d <= 0 or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} must be above zero, with at most 4 decimals.", code="bad_quantity")
    return d


def create_rule(*, actor, company: Company, branch: Branch, variant_id: int, location_id: int, priority: int = 10, max_quantity=None) -> PutawayRule:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    loc = StockLocation.objects.unscoped().filter(pk=location_id, company_id=company.pk, branch_id=branch.pk).first()
    if loc is None or not loc.is_active:
        raise ValidationFailure("Choose an active bin of this branch.", code="bad_location")
    if loc.kind != StockLocation.BIN:
        raise ValidationFailure("Putaway rules point at bins, not zones or receiving areas.", code="not_a_bin")
    rule = catalog_sel.stock_rules({variant_id}).get(variant_id)
    if rule is None or rule.company_id != company.pk:
        raise ValidationFailure("Unknown product.", code="unknown_variant")
    if priority < 0:
        raise ValidationFailure("Priority cannot be negative.", code="bad_priority")
    cap = _qty(max_quantity, "Capacity", allow_blank=True)
    try:
        with transaction.atomic():
            rule = PutawayRule.objects.unscoped().create(company=company, branch=branch, variant_id=variant_id, location=loc, priority=priority, max_quantity=cap)
            audit.record(action="inventory.putaway.created", actor=actor, obj=rule, after={"variant": variant_id, "location": loc.code, "max": str(cap) if cap else None})
    except IntegrityError:
        raise Conflict("That item already has a rule for that bin.", code="duplicate_rule") from None
    return rule


def update_rule(*, actor, rule: PutawayRule, priority: int | None = None, max_quantity=..., ) -> PutawayRule:
    rbac.require_perm(actor, MANAGE, rule.company_id, rule.branch_id)
    with transaction.atomic():
        r = PutawayRule.objects.unscoped().select_for_update().get(pk=rule.pk)
        before = audit.snapshot(r)
        if priority is not None:
            if priority < 0:
                raise ValidationFailure("Priority cannot be negative.", code="bad_priority")
            r.priority = priority
        if max_quantity is not ...:
            r.max_quantity = _qty(max_quantity, "Capacity", allow_blank=True)
        r.save()
        audit.record(action="inventory.putaway.updated", actor=actor, obj=r, before=before, after=audit.snapshot(r))
    return r


def delete_rule(*, actor, rule: PutawayRule) -> None:
    rbac.require_perm(actor, MANAGE, rule.company_id, rule.branch_id)
    with transaction.atomic():
        r = PutawayRule.objects.unscoped().select_for_update().get(pk=rule.pk)
        audit.record(action="inventory.putaway.deleted", actor=actor, obj=r, before=audit.snapshot(r))
        r.delete()


@dataclass(frozen=True)
class Placement:
    location_id: int
    code: str
    quantity: Decimal
    room_before: Decimal | None  # None: no limit


def suggest(*, actor, company: Company, branch: Branch, variant_id: int, quantity) -> dict:
    rbac.require_perm(actor, VIEW, company.pk, branch.pk)
    want = _qty(quantity, "Quantity")
    rules = list(PutawayRule.objects.for_user(actor).filter(company=company, branch=branch, variant_id=variant_id, location__is_active=True)
                 .select_related("location").order_by("priority", "pk"))
    left, placements = want, []
    for rule in rules:
        if left <= 0:
            break
        if rule.max_quantity is None:
            room = None
            put = left
        else:
            held = StockQuant.objects.for_user(actor).filter(company=company, branch=branch, variant_id=variant_id, location=rule.location).aggregate(q=Sum("quantity"))["q"] or ZERO
            room = max(ZERO, rule.max_quantity - held)
            put = min(left, room)
        if put > 0:
            placements.append(Placement(rule.location_id, rule.location.code, put, room))
            left -= put
    return dict(variant=variant_id, quantity=want, placements=placements, unplaced=left, has_rules=bool(rules))
