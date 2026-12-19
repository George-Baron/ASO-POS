"""Pricing writes. A price list is a workflow document: editable as a draft, live only after approval and publishing
(doc 15 §2.4). Live lists are never edited: ``revise_price_list`` clones one into a new draft that replaces it on publish."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.catalog.selectors import catalogue as catalog_sel
from apps.catalog.selectors import packaging as pack_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac, workflow
from apps.inventory.pricing import selectors as sel
from apps.inventory.pricing.models import (
    FIXED,
    MARGIN,
    MARKUP,
    PriceHistory,
    PriceLevel,
    PriceList,
    PriceListItem,
    PricingSettings,
    StandardCost,
)

VIEW, MANAGE, PUBLISH = "inventory.pricing.view", "inventory.pricing.manage", "inventory.pricing.publish"
FOUR = Decimal("0.0001")
ENABLED_COSTING_METHODS = {"fifo"}  # Average and Standard are built and tested but switched off for the first release
STANDARD_LEVELS = [("retail", "Retail"), ("wholesale", "Wholesale"), ("distributor", "Distributor"), ("bulk", "Bulk"),
                   ("special", "Special"), ("corporate", "Corporate"), ("promotional", "Promotional"),
                   ("contract", "Contract"), ("minimum", "Minimum"), ("maximum", "Maximum")]
METHOD_CODES = {FIXED, MARKUP, MARGIN}
MAX_ITEMS = 5000


@dataclass(frozen=True)
class ItemIn:
    variant_id: int
    method: str
    value: Decimal
    min_quantity: Decimal = Decimal(1)
    packaging_id: int | None = None  # None = priced per base unit


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code=code)
    return d


def _check_formula(method: str, value, label: str) -> Decimal:
    if method not in METHOD_CODES:
        raise ValidationFailure(f"{label}: unknown pricing method {method!r}.", code="bad_method")
    v = _dec(value, f"{label}: value", "bad_value")
    if v < 0:
        raise ValidationFailure(f"{label}: value cannot be negative.", code="bad_value")
    if method == MARGIN and v >= 100:
        raise ValidationFailure(f"{label}: a target margin must be below 100%.", code="bad_margin")
    return v


# --- levels, settings, standard costs -------------------------------------------------------------------
def create_level(*, actor, company: Company, code: str, name: str, sort_order: int = 0) -> PriceLevel:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    code, name = (code or "").strip().lower(), (name or "").strip()
    if not code or not name:
        raise ValidationFailure("A price level needs a code and a name.", code="name_required")
    try:
        with transaction.atomic():
            lv = PriceLevel.objects.unscoped().create(company=company, code=code, name=name, sort_order=sort_order)
            audit.record(action="inventory.pricelevel.created", actor=actor, obj=lv, after=audit.snapshot(lv))
    except IntegrityError as e:
        raise Conflict("A price level with that code already exists.", code="duplicate_code") from e
    return lv


def create_standard_levels(*, actor, company: Company) -> list[PriceLevel]:
    """Add the ten levels from the pricing plan that do not exist yet. Explicit, never automatic."""
    rbac.require_company_perm(actor, MANAGE, company.pk)
    have = {c.lower() for c in PriceLevel.objects.unscoped().filter(company=company).values_list("code", flat=True)}
    return [create_level(actor=actor, company=company, code=c, name=n, sort_order=i * 10)
            for i, (c, n) in enumerate(STANDARD_LEVELS) if c not in have]


def set_level_active(*, actor, level: PriceLevel, active: bool) -> PriceLevel:
    rbac.require_company_perm(actor, MANAGE, level.company_id)
    before = audit.snapshot(level)
    level.is_active = active
    level.save(update_fields=["is_active", "updated_at"])
    audit.record(action="inventory.pricelevel.updated", actor=actor, obj=level, before=before, after=audit.snapshot(level))
    return level


def set_settings(*, actor, company: Company, costing_method: str | None = None, rounding_step=None) -> PricingSettings:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    if costing_method is not None and costing_method not in {"fifo", "average", "standard"}:
        raise ValidationFailure("Unknown costing method.", code="bad_costing_method")
    if costing_method is not None and costing_method not in ENABLED_COSTING_METHODS:
        raise Conflict(f"{costing_method} costing is built but not enabled in this release.", code="costing_method_not_enabled")
    step = None
    if rounding_step is not None:
        step = _dec(rounding_step, "Rounding step", "bad_rounding")
        if not 0 < step <= 1000:
            raise ValidationFailure("The rounding step must be above 0 and at most 1000.", code="bad_rounding")
    with transaction.atomic():
        row = PricingSettings.objects.unscoped().filter(company=company).first()
        before = audit.snapshot(row) if row else None
        row = row or PricingSettings(company=company)
        if costing_method is not None:
            row.costing_method = costing_method
        if step is not None:
            row.rounding_step = step
        row.save()
        audit.record(action="inventory.pricing_settings.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row


def set_standard_cost(*, actor, company: Company, variant_id: int, cost) -> StandardCost:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    c = _dec(cost, "Cost", "bad_cost")
    if c < 0:
        raise ValidationFailure("Cost cannot be negative.", code="bad_cost")
    _check_variants(company, [variant_id])
    with transaction.atomic():
        row = StandardCost.objects.unscoped().filter(company=company, variant_id=variant_id).first()
        before = audit.snapshot(row) if row else None
        row = row or StandardCost(company=company, variant_id=variant_id)
        row.cost = c
        row.save()
        audit.record(action="inventory.standard_cost.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row


def _check_variants(company: Company, variant_ids) -> None:
    rules = catalog_sel.stock_rules(set(variant_ids))
    for vid in set(variant_ids):
        r = rules.get(vid)
        if r is None or r.company_id != company.pk:
            raise ValidationFailure("Unknown product variant.", code="unknown_variant")


# --- price lists -----------------------------------------------------------------------------------------
def _clean_items(company: Company, items: list[ItemIn]) -> list[ItemIn]:
    if len(items) > MAX_ITEMS:
        raise ValidationFailure(f"At most {MAX_ITEMS} items per price list.", code="too_many_items")
    out, seen = [], set()
    for i, it in enumerate(items, 1):
        n = f"Item {i}"
        v = _check_formula(it.method, it.value, n)
        q = _dec(it.min_quantity, f"{n}: minimum quantity", "bad_quantity")
        if q <= 0:
            raise ValidationFailure(f"{n}: minimum quantity must be above zero.", code="bad_quantity")
        if (it.variant_id, it.packaging_id, q) in seen:
            raise ValidationFailure(f"{n}: that product, pack and quantity tier appear twice.", code="duplicate_item")
        seen.add((it.variant_id, it.packaging_id, q))
        out.append(ItemIn(it.variant_id, it.method, v, q, it.packaging_id))
    _check_variants(company, [i.variant_id for i in out])
    for i in out:
        if i.packaging_id is not None:
            pack_sel.get_pack(company.pk, i.variant_id, i.packaging_id)  # unknown / inactive pack is refused
    return out


def _write_items(price_list: PriceList, items: list[ItemIn]) -> None:
    PriceListItem.objects.unscoped().filter(price_list=price_list).delete()
    PriceListItem.objects.unscoped().bulk_create([
        PriceListItem(price_list=price_list, variant_id=i.variant_id, min_quantity=i.min_quantity,
                       packaging_id=i.packaging_id, method=i.method, value=i.value)
        for i in items])


def create_price_list(*, actor, company: Company, name: str, level: PriceLevel, start_date: date, end_date: date | None = None,
                      branch: Branch | None = None, priority: int = 0, default_method: str = "", default_value=None,
                      items: list[ItemIn] | None = None, supersedes: PriceList | None = None) -> PriceList:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk if branch else None)
    name = (name or "").strip()
    if not name:
        raise ValidationFailure("A price list needs a name.", code="name_required")
    if level.company_id != company.pk or not level.is_active:
        raise ValidationFailure("Choose an active price level of this company.", code="bad_level")
    if branch is not None and branch.company_id != company.pk:
        raise ValidationFailure("Branch does not belong to the company.", code="company_mismatch")
    if end_date is not None and end_date < start_date:
        raise ValidationFailure("The list cannot end before it starts.", code="bad_dates")
    dv = None
    if default_method:
        if default_method == FIXED:
            raise ValidationFailure("A default rule must be a markup or margin, not a fixed price.", code="bad_method")
        dv = _check_formula(default_method, default_value, "Default rule")
    elif default_value not in (None, ""):
        raise ValidationFailure("Choose a method for the default rule.", code="bad_method")
    clean = _clean_items(company, items or [])
    with transaction.atomic():
        pl = PriceList.objects.unscoped().create(
            company=company, branch=branch, name=name[:120], level=level, currency=company.base_currency, priority=priority,
            start_date=start_date, end_date=end_date, default_method=default_method or "", default_value=dv,
            supersedes=supersedes, created_by=actor)
        _write_items(pl, clean)
        audit.record(action="inventory.pricelist.created", actor=actor, obj=pl,
                     after={**audit.snapshot(pl), "items": len(clean)})
    return pl


def replace_items(*, actor, price_list: PriceList, items: list[ItemIn]) -> PriceList:
    rbac.require_perm(actor, MANAGE, price_list.company_id, price_list.branch_id)
    if price_list.status != "draft":
        raise Conflict("Only a draft price list can be edited; revise a live one instead.", code="not_draft")
    company = Company.objects.unscoped().get(pk=price_list.company_id)
    clean = _clean_items(company, items)
    with transaction.atomic():
        locked = PriceList.objects.unscoped().select_for_update().get(pk=price_list.pk)
        if locked.status != "draft":
            raise Conflict("Only a draft price list can be edited; revise a live one instead.", code="not_draft")
        _write_items(price_list, clean)
        audit.record(action="inventory.pricelist.items_replaced", actor=actor, obj=price_list, extra={"items": len(clean)})
    return price_list


def submit_price_list(*, actor, price_list: PriceList):
    """Send for approval. The approval amount is the number of items (a policy can tier by size); the summary says how
    many are priced below cost so the approver sees it."""
    rbac.require_perm(actor, MANAGE, price_list.company_id, price_list.branch_id)
    n = PriceListItem.objects.unscoped().filter(price_list=price_list).count()
    if n == 0 and not price_list.default_method:
        raise ValidationFailure("An empty price list cannot be submitted.", code="empty_list")
    low = len(sel.below_cost_items(price_list))
    summary = f"Price list {price_list.name}: {n} items" + (f", {low} priced below cost" if low else "")
    return workflow.request_approval(price_list, actor=actor, amount=Decimal(max(n, 1)), summary=summary)


def cancel_price_list(*, actor, price_list: PriceList, reason: str) -> None:
    rbac.require_perm(actor, MANAGE, price_list.company_id, price_list.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to cancel.", code="reason_required")
    workflow.transition(price_list, "cancelled", actor=actor, reason=reason.strip())


def publish_price_list(*, actor, price_list: PriceList) -> PriceList:
    """Make an approved list live: snapshot every item into price history, retire the list it replaces."""
    rbac.require_perm(actor, PUBLISH, price_list.company_id, price_list.branch_id)
    if price_list.status != "approved":
        raise Conflict(f"Only an approved price list can be published; this one is {price_list.status}.", code="not_approved")
    with transaction.atomic():
        workflow.transition(price_list, "processing", actor=actor)
        _, step = sel.get_settings(price_list.company_id)
        rows = []
        for it in PriceListItem.objects.unscoped().filter(price_list=price_list):
            cost = sel.pack_cost(price_list.company_id, it.variant_id, it.packaging_id, branch_id=price_list.branch_id)
            price = sel.price_from_formula(it.method, it.value, cost, step)
            rows.append(PriceHistory(company_id=price_list.company_id, price_list=price_list, variant_id=it.variant_id,
                                     min_quantity=it.min_quantity, packaging_id=it.packaging_id, method=it.method, value=it.value, price=price, cost=cost,
                                     below_cost=bool(price is not None and cost is not None and price < cost), actor=actor))
        PriceHistory.objects.unscoped().bulk_create(rows)
        old = price_list.supersedes
        if old is not None and old.is_active:
            PriceList.objects.unscoped().filter(pk=old.pk).update(is_active=False)
            audit.record(action="inventory.pricelist.superseded", actor=actor, obj=old, extra={"by": price_list.pk})
        workflow.transition(price_list, "completed", actor=actor)
        audit.record(action="inventory.pricelist.published", actor=actor, obj=price_list,
                     extra={"items": len(rows), "below_cost": sum(1 for r in rows if r.below_cost)})
    price_list.refresh_from_db()
    return price_list


def deactivate_price_list(*, actor, price_list: PriceList, reason: str) -> PriceList:
    rbac.require_perm(actor, PUBLISH, price_list.company_id, price_list.branch_id)
    if price_list.status != "completed":
        raise Conflict("Only a live price list can be withdrawn.", code="not_live")
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to withdraw a price list.", code="reason_required")
    with transaction.atomic():
        PriceList.objects.unscoped().filter(pk=price_list.pk).update(is_active=False)
        audit.record(action="inventory.pricelist.withdrawn", actor=actor, obj=price_list, extra={"reason": reason.strip()[:500]})
    price_list.refresh_from_db()
    return price_list


def revise_price_list(*, actor, price_list: PriceList) -> PriceList:
    """Copy a live list into a new draft that will replace it when published."""
    rbac.require_perm(actor, MANAGE, price_list.company_id, price_list.branch_id)
    if price_list.status != "completed":
        raise Conflict("Only a live price list can be revised.", code="not_live")
    if PriceList.objects.unscoped().filter(supersedes=price_list).exists():
        raise Conflict("This price list already has a revision.", code="already_revised")
    company = Company.objects.unscoped().get(pk=price_list.company_id)
    items = [ItemIn(i.variant_id, i.method, i.value, i.min_quantity, i.packaging_id)
             for i in PriceListItem.objects.unscoped().filter(price_list=price_list)]
    return create_price_list(
        actor=actor, company=company, name=price_list.name, level=price_list.level, start_date=price_list.start_date,
        end_date=price_list.end_date, branch=price_list.branch, priority=price_list.priority,
        default_method=price_list.default_method, default_value=price_list.default_value, items=items, supersedes=price_list)
