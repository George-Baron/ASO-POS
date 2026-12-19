"""Replenishment suggestions: what to buy, from reorder level, lead time and how fast it sells.

For each item with a reorder level at a branch:
    rate      = base units issued by sales over the last ``days`` days / days
    cover     = rate x lead time days + the reorder level
    suggest   = max(cover - (available + incoming), reorder quantity if set and something is needed)
A suggestion is only a suggestion. Turning it into a requisition is done in purchasing; nothing here creates a purchase order.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.core.models import Branch
from apps.core.services import rbac
from apps.inventory.models import ReorderLevel, StockMoveLine
from apps.inventory.services import availability as av

ZERO = Decimal(0)
FOUR = Decimal("0.0001")
SALE_SOURCES = ("sale",)


def sales_rate(branch_id: int, variant_id: int, days: int, *, now=None) -> Decimal:
    now = now or timezone.now()
    since = now - timedelta(days=days)
    issued = (StockMoveLine.objects.unscoped().filter(move__branch_id=branch_id, variant_id=variant_id, move__source_type__in=SALE_SOURCES,
                                                      move__move_type="issue", move__posted_at__gte=since, move__posted_at__lte=now)
              .aggregate(q=Sum("quantity"))["q"] or ZERO)
    return (issued / Decimal(days)).quantize(FOUR)


def suggest(*, actor, branch: Branch, days: int = 30, incoming: dict[int, Decimal] | None = None, now=None) -> list[dict]:
    rbac.require_perm(actor, "inventory.reorder.view", branch.company_id, branch.pk)
    days = max(int(days), 1)
    incoming = incoming or {}
    out = []
    for lv in ReorderLevel.objects.unscoped().filter(branch=branch).select_related("variant__product").order_by("variant_id"):
        pos = av.position(branch.pk, lv.variant_id)
        rate = sales_rate(branch.pk, lv.variant_id, days, now=now)
        cover = (rate * lv.lead_time_days + lv.min_quantity).quantize(FOUR)
        have = pos.available + incoming.get(lv.variant_id, ZERO)
        need = cover - have
        if need <= 0:
            continue
        qty = max(need, lv.reorder_quantity or ZERO)
        qty = qty.quantize(FOUR, rounding=ROUND_CEILING)
        out.append({"variant": lv.variant_id, "sku": lv.variant.sku, "name": lv.variant.product.name, "available": f"{pos.available:f}", "incoming": f"{incoming.get(lv.variant_id, ZERO):f}",
                    "daily_rate": f"{rate:f}", "lead_time_days": lv.lead_time_days, "reorder_level": f"{lv.min_quantity:f}", "suggested_quantity": f"{qty:f}"})
    return out
