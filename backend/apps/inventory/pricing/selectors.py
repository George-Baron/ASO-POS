"""Pricing reads: current cost, formula arithmetic and ``resolve_price`` (doc 15 §2: one resolver, backend authority)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q, Sum

from apps.catalog.selectors import packaging as pack_sel
from apps.core.exceptions import ValidationFailure
from apps.inventory.models import StockLayer, StockQuant
from apps.inventory.pricing.models import (
    FIXED,
    MARGIN,
    MARKUP,
    PriceList,
    PriceListItem,
    PricingSettings,
    StandardCost,
)

ZERO, ONE, HUNDRED, FOUR = Decimal(0), Decimal(1), Decimal(100), Decimal("0.0001")
WORKFLOW_LIVE = "completed"


def money(x: Decimal) -> Decimal:
    return x.quantize(FOUR, rounding=ROUND_HALF_UP)


def round_to_step(x: Decimal, step: Decimal) -> Decimal:
    return money((x / step).quantize(ONE, rounding=ROUND_HALF_UP) * step)


def price_from_formula(method: str, value: Decimal, cost: Decimal | None, step: Decimal = FOUR) -> Decimal | None:
    """Exact-decimal price for a formula. ``markup``: cost x (1 + m). ``margin``: cost / (1 - g). ``fixed``: the value.
    Returns None when the formula needs a cost that is not known."""
    if method == FIXED:
        return money(value)
    if cost is None:
        return None
    if method == MARKUP:
        return round_to_step(cost * (ONE + value / HUNDRED), step)
    if method == MARGIN:
        if not 0 <= value < HUNDRED:
            raise ValidationFailure("A target margin must be at least 0 and below 100%.", code="bad_margin")
        return round_to_step(cost / (ONE - value / HUNDRED), step)
    raise ValidationFailure(f"Unknown pricing method {method!r}.", code="bad_method")


def margin_pct(price: Decimal, cost: Decimal) -> Decimal | None:
    return None if price == 0 else (price - cost) / price * HUNDRED


def markup_pct(price: Decimal, cost: Decimal) -> Decimal | None:
    return None if cost == 0 else (price - cost) / cost * HUNDRED


def get_settings(company_id: int) -> tuple[str, Decimal]:
    s = PricingSettings.objects.unscoped().filter(company_id=company_id).first()
    return (s.costing_method, s.rounding_step) if s else ("fifo", ONE)


def current_cost(company_id: int, variant_id: int, *, branch_id: int | None = None, method: str | None = None) -> Decimal | None:
    """Unit cost under the company's costing method (or ``method``). FIFO: the cost of the oldest unissued layer
    (the last layer's cost when nothing is on hand). Average: value / quantity on hand. Standard: the set cost."""
    method = method or get_settings(company_id)[0]
    layers = StockLayer.objects.unscoped().filter(company_id=company_id, variant_id=variant_id)
    if branch_id is not None:
        layers = layers.filter(branch_id=branch_id)
    if method == "standard":
        sc = StandardCost.objects.unscoped().filter(company_id=company_id, variant_id=variant_id).first()
        return money(sc.cost) if sc else None
    live = layers.filter(is_debt=False, remaining__gt=0)
    if method == "average":
        rows = list(live.values_list("remaining", "unit_cost"))
        qty = sum((r for r, _ in rows), ZERO)
        return money(sum((r * c for r, c in rows), ZERO) / qty) if qty > 0 else _last_cost(layers)
    first = live.order_by("received_at", "pk").first()
    return money(first.unit_cost) if first else _last_cost(layers)


def _last_cost(layers) -> Decimal | None:
    last = layers.filter(is_debt=False).order_by("-received_at", "-pk").first()
    return money(last.unit_cost) if last else None


def pack_cost(company_id: int, variant_id: int, packaging_id: int | None, *, branch_id: int | None = None) -> Decimal | None:
    """Cost of one pack: the base-unit cost x the pack's factor (cost is always held per base unit)."""
    cost = current_cost(company_id, variant_id, branch_id=branch_id)
    if cost is None or packaging_id is None:
        return cost
    return money(cost * pack_sel.get_pack(company_id, variant_id, packaging_id, allow_inactive=True).factor)


@dataclass
class PriceResult:
    unit_price: Decimal
    price_list_id: int
    price_list_name: str
    level_code: str
    method: str
    value: Decimal
    min_quantity: Decimal | None  # the quantity tier that matched; None for a list's default rule
    cost: Decimal | None
    below_cost: bool
    margin_pct: Decimal | None
    markup_pct: Decimal | None
    losers: list[dict] = field(default_factory=list)  # other eligible lists and why they lost
    packaging_id: int | None = None  # the pack this price is for; None = base unit
    factor: Decimal = ONE  # base units in one priced unit
    derived: bool = False  # True when the pack had no price of its own and this is the piece price x factor


def eligible_lists(company_id: int, on_date: date, branch_id: int | None, level_code: str | None):
    qs = PriceList.objects.unscoped().filter(company_id=company_id, status=WORKFLOW_LIVE, is_active=True,
                                             start_date__lte=on_date).filter(Q(end_date__isnull=True) | Q(end_date__gte=on_date))
    qs = qs.filter(Q(branch_id__isnull=True) | Q(branch_id=branch_id)) if branch_id else qs.filter(branch_id__isnull=True)
    if level_code:
        qs = qs.filter(level__code__iexact=level_code, level__is_active=True)
    else:
        qs = qs.filter(level__is_active=True)
    return qs.select_related("level")


def _tier(items: list[PriceListItem], quantity: Decimal) -> PriceListItem | None:
    fits = [i for i in items if i.min_quantity <= quantity]
    return max(fits, key=lambda i: i.min_quantity) if fits else None


def resolve_price(company_id: int, variant_id: int, *, branch_id: int | None = None, quantity: Decimal | int | str = 1,
                  level_code: str | None = None, on_date: date | None = None, packaging_id: int | None = None) -> PriceResult:
    """The unit price for a variant, and which price list decided it. Overlapping lists resolve by priority (higher
    wins), then a branch-specific list over a company-wide one, then the later start date, then the newer list.
    Raises ``no_price`` if no live list prices the variant. A price below cost is flagged, not hidden.
    With ``packaging_id`` the price is per pack, ``quantity`` counts packs and cost is cost x factor; a pack with no
    price of its own falls back to the piece price x factor and the result says ``derived``."""
    qty = Decimal(str(quantity))
    if qty <= 0:
        raise ValidationFailure("Quantity must be above zero.", code="bad_quantity")
    on_date = on_date or date.today()
    _, step = get_settings(company_id)
    factor = ONE
    if packaging_id is not None:
        factor = pack_sel.get_pack(company_id, variant_id, packaging_id).factor
    cost = pack_cost(company_id, variant_id, packaging_id, branch_id=branch_id)
    lists = list(eligible_lists(company_id, on_date, branch_id, level_code))
    items: dict[int, list[PriceListItem]] = {}
    for it in PriceListItem.objects.unscoped().filter(price_list__in=lists, variant_id=variant_id,
                                                                                   packaging_id=packaging_id):
        items.setdefault(it.price_list_id, []).append(it)
    candidates, skipped = [], []
    for pl in lists:
        it = _tier(items.get(pl.pk, []), qty)
        method, value, tier = (it.method, it.value, it.min_quantity) if it else (pl.default_method, pl.default_value, None)
        if packaging_id is not None and not it:
            continue  # a list's default rule is for pieces; a pack without its own item is derived below
        if not method:
            continue  # this list says nothing about the variant
        price = price_from_formula(method, value, cost, step)
        if price is None:
            skipped.append({"price_list": pl.name, "reason": "needs a cost and none is known"})
            continue
        candidates.append((pl, method, value, tier, price))
    if not candidates and packaging_id is not None:
        base = resolve_price(company_id, variant_id, branch_id=branch_id, quantity=qty * factor, level_code=level_code, on_date=on_date)
        price = money(base.unit_price * factor)
        base.unit_price, base.packaging_id, base.factor, base.derived = price, packaging_id, factor, True
        base.cost, base.min_quantity = cost, None
        base.below_cost = cost is not None and price < cost
        base.margin_pct = margin_pct(price, cost) if cost is not None else None
        base.markup_pct = markup_pct(price, cost) if cost is not None else None
        return base
    if not candidates:
        raise ValidationFailure("No live price list prices this product.", code="no_price", extra={"skipped": skipped})
    candidates.sort(key=lambda c: (-c[0].priority, c[0].branch_id is None, -c[0].start_date.toordinal(), -c[0].pk))
    pl, method, value, tier, price = candidates[0]
    losers = [{"price_list": c[0].name, "priority": c[0].priority, "price": str(c[4]),
               "reason": "lower priority" if c[0].priority < pl.priority else "tie broken by branch, start date, then recency"}
              for c in candidates[1:]] + skipped
    return PriceResult(
        unit_price=price, price_list_id=pl.pk, price_list_name=pl.name, level_code=pl.level.code, method=method, value=value,
        min_quantity=tier, cost=cost, below_cost=cost is not None and price < cost,
        margin_pct=margin_pct(price, cost) if cost is not None else None,
        markup_pct=markup_pct(price, cost) if cost is not None else None, losers=losers,
        packaging_id=packaging_id, factor=factor)


def below_cost_items(price_list: PriceList) -> list[dict]:
    """Items of a list whose price is under the variant's current cost (shown to the approver before publishing)."""
    _, step = get_settings(price_list.company_id)
    out = []
    for it in PriceListItem.objects.unscoped().filter(price_list=price_list).select_related("variant"):
        cost = pack_cost(price_list.company_id, it.variant_id, it.packaging_id, branch_id=price_list.branch_id)
        price = price_from_formula(it.method, it.value, cost, step)
        if price is not None and cost is not None and price < cost:
            out.append({"variant_id": it.variant_id, "packaging_id": it.packaging_id, "sku": it.variant.sku, "min_quantity": str(it.min_quantity),
                        "price": str(price), "cost": str(cost)})
    return out


def on_hand_total(company_id: int, variant_id: int) -> Decimal:
    return StockQuant.objects.unscoped().filter(company_id=company_id, variant_id=variant_id).aggregate(q=Sum("quantity"))["q"] or ZERO
