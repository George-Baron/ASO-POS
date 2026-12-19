from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac
from apps.inventory.models import ReorderLevel

MANAGE = "inventory.reorder.manage"
FOUR = Decimal("0.0001")


def _num(value, label: str, *, allow_blank=False, allow_zero=False):
    if allow_blank and value in (None, ""):
        return None
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_quantity") from None
    if not d.is_finite() or d < 0 or (d == 0 and not allow_zero) or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} must be {'zero or ' if allow_zero else ''}above zero, with at most 4 decimals.", code="bad_quantity")
    return d


def set_level(*, actor, company: Company, branch: Branch, variant_id: int, min_quantity, reorder_quantity=None, lead_time_days=None) -> ReorderLevel:
    """Set or change an item's reorder level at a branch."""
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    rule = catalog_sel.stock_rules({variant_id}).get(variant_id)
    if rule is None or rule.company_id != company.pk:
        raise ValidationFailure("Unknown product.", code="unknown_variant")
    lo, rq = _num(min_quantity, "Minimum", allow_zero=True), _num(reorder_quantity, "Reorder quantity", allow_blank=True)
    with transaction.atomic():
        row = ReorderLevel.objects.unscoped().select_for_update().filter(branch=branch, variant_id=variant_id).first()
        before = audit.snapshot(row) if row else None
        row = row or ReorderLevel(company=company, branch=branch, variant_id=variant_id)
        row.min_quantity, row.reorder_quantity = lo, rq
        if lead_time_days is not None:
            if not isinstance(lead_time_days, int) or lead_time_days < 0 or lead_time_days > 365:
                raise ValidationFailure("Lead time must be a whole number of days, 0 to 365.", code="bad_lead_time")
            row.lead_time_days = lead_time_days
        row.save()
        audit.record(action="inventory.reorder.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row


def remove_level(*, actor, level: ReorderLevel) -> None:
    rbac.require_perm(actor, MANAGE, level.company_id, level.branch_id)
    with transaction.atomic():
        row = ReorderLevel.objects.unscoped().select_for_update().get(pk=level.pk)
        audit.record(action="inventory.reorder.removed", actor=actor, obj=row, before=audit.snapshot(row))
        row.delete()
