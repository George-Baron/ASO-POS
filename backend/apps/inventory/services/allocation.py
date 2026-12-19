"""FEFO / FIFO allocation: which bin and batch a pick should take its stock from.

Products that track expiry are allocated First-Expiry-First-Out: the batch that expires soonest goes first, batches with
no expiry date last. Every other product is First-In-First-Out (oldest batch, then the bin the company sorted first).
Expired stock, stock on hold, stock in transit and stock reserved for another document are never allocated.
Allocating moves no stock; it records the choice (``StockAllocation``) so the pick shows it.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac
from apps.inventory.models import StockAllocation, StockQuant
from apps.inventory.services import availability as av

ZERO = Decimal(0)
PICKABLE = ("bin", "zone")


@dataclass(frozen=True)
class Pick:
    location_id: int
    location_code: str
    batch_id: int | None
    batch_number: str
    expiry_on: date | None
    quantity: Decimal


def plan(*, branch_id: int, variant_id: int, quantity: Decimal, today: date | None = None, reserved_for: tuple[str, str] | None = None,
         location_id: int | None = None) -> tuple[list[Pick], Decimal, str]:
    """Work out the picks without recording anything. Returns (picks, shortfall, method). ``location_id`` limits it to one bin (the till's own stock)."""
    today = today or timezone.localdate()
    rule = catalog_sel.stock_rules([variant_id])[variant_id]
    method = "fefo" if rule.track_expiry else "fifo"
    qs = StockQuant.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id, quantity__gt=0)
    qs = qs.filter(location_id=location_id) if location_id else qs.filter(location__kind__in=PICKABLE)
    quants = list(qs.select_related("location"))
    batches = catalog_sel.batch_facts({q.batch_id for q in quants if q.batch_id})
    held = av._net_held(branch_id, variant_id)
    reserved = av._net_reserved(branch_id, variant_id, reserved_for)
    # quantity each batch may give, after holds and other documents' reservations
    cap_batch: dict[int | None, Decimal] = defaultdict(lambda: ZERO)
    for q in quants:
        b = batches.get(q.batch_id)
        if b is not None and b.expiry_on is not None and b.expiry_on < today:
            continue
        here = q.quantity - held.get((q.batch_id, q.location_id), ZERO)
        cap_batch[q.batch_id] += max(here, ZERO)
    for bid in list(cap_batch):
        wide = held.get((bid, None), ZERO)
        cap_batch[bid] = max(cap_batch[bid] - wide - (reserved.get(bid, ZERO) if bid is not None else ZERO), ZERO)
    variant_wide = held.get((None, None), ZERO) + reserved.get(None, ZERO)
    if method == "fefo":
        order = lambda q: (batches[q.batch_id].expiry_on is None if q.batch_id else True, batches[q.batch_id].expiry_on or date.max if q.batch_id else date.max, q.batch_id or 0, q.location.sort_order, q.location.code)  # noqa: E731
    else:
        order = lambda q: (q.batch_id or 0, q.location.sort_order, q.location.code)  # noqa: E731
    left = quantity
    total_cap = max(sum(cap_batch.values(), ZERO) - variant_wide, ZERO)
    left_total = min(left, total_cap)
    picks: list[Pick] = []
    for q in sorted(quants, key=order):
        if left_total <= 0:
            break
        b = batches.get(q.batch_id)
        if b is not None and b.expiry_on is not None and b.expiry_on < today:
            continue
        room_loc = max(q.quantity - held.get((q.batch_id, q.location_id), ZERO), ZERO)
        take = min(room_loc, cap_batch[q.batch_id], left_total)
        if take <= 0:
            continue
        picks.append(Pick(q.location_id, q.location.code, q.batch_id, b.batch_number if b else "", b.expiry_on if b else None, take))
        cap_batch[q.batch_id] -= take
        left_total -= take
    got = sum((p.quantity for p in picks), ZERO)
    return picks, quantity - got, method


def allocate(*, actor, company: Company, branch: Branch, source_type: str, source_id, variant_id: int, quantity, allow_short: bool = False,
             today: date | None = None, reserved_for: tuple[str, str] | None = None) -> tuple[list[StockAllocation], Decimal]:
    """Choose and record the picks for a document. Refuses a short allocation unless ``allow_short``. Returns (rows, shortfall).
    Calling again for the same document and item first finds the picks already recorded and returns them (a retry never doubles)."""
    rbac.require_perm(actor, "inventory.reservation.manage", company.pk, branch.pk)
    q = av._qty(quantity)
    source_id = str(source_id)
    with transaction.atomic():
        av.lock_item(branch.pk, variant_id)
        existing = list(StockAllocation.objects.unscoped().filter(company=company, branch=branch, source_type=source_type, source_id=source_id, variant_id=variant_id))
        if existing:
            return existing, ZERO
        picks, short, method = plan(branch_id=branch.pk, variant_id=variant_id, quantity=q, today=today, reserved_for=reserved_for or (source_type, source_id))
        if short > 0 and not allow_short:
            raise Conflict(f"Only {q - short:f} can be allocated (short by {short:f}). Expired, held or reserved stock is not allocated.", code="insufficient_available",
                           extra={"short": f"{short:f}"})
        rows = [StockAllocation.objects.unscoped().create(company=company, branch=branch, source_type=source_type, source_id=source_id, variant_id=variant_id,
                                                          batch_id=p.batch_id, location_id=p.location_id, quantity=p.quantity, method=method, created_by=actor) for p in picks]
        if rows:
            audit.record(action="inventory.allocation.made", actor=actor, obj=rows[0], extra={"source": f"{source_type}:{source_id}", "rows": len(rows), "method": method})
    return rows, short
