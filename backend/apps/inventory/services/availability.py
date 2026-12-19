"""Availability: on hand, reserved, held, and what is left to promise.

    available = on hand - reserved - held        (stock in an expired batch counts as nothing)

Reservations and holds are append-only events (see models/availability.py); this module reads them and writes new ones.
Everything is in BASE units. A reservation or a hold may name a batch, or leave it empty to mean "any of this item".
Two people reserving the last unit are serialised by a per-(branch, item) database lock, so exactly one wins.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import connection, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac
from apps.inventory.models import StockHoldEvent, StockQuant, StockReservationEvent

ZERO = Decimal(0)
FOUR = Decimal("0.0001")
RESERVE = "inventory.reservation.manage"


def _qty(value, label="Quantity") -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_quantity") from None
    if not d.is_finite() or d <= 0 or d != d.quantize(FOUR):
        raise ValidationFailure(f"{label} must be more than zero, with at most 4 decimals.", code="bad_quantity")
    return d


def lock_item(branch_id: int, variant_id: int) -> None:
    """Serialise everything that changes what may be promised of one item at one branch (held until the transaction ends)."""
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", [branch_id % 2147483647, variant_id % 2147483647])


@dataclass(frozen=True)
class Position:
    on_hand: Decimal
    reserved: Decimal
    held: Decimal
    expired: Decimal
    available: Decimal

    def as_dict(self) -> dict:
        return {k: f"{v.quantize(FOUR):f}" for k, v in self.__dict__.items()}


def _net_reserved(branch_id, variant_id, exclude: tuple[str, str] | None = None) -> dict[int | None, Decimal]:
    qs = StockReservationEvent.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id)
    if exclude is not None:
        qs = qs.exclude(source_type=exclude[0], source_id=exclude[1])
    out: dict[int | None, Decimal] = defaultdict(lambda: ZERO)
    for r in qs.values("batch_id", "kind").annotate(q=Sum("quantity")):
        out[r["batch_id"]] += r["q"] if r["kind"] == "reserve" else -r["q"]
    return {k: v for k, v in out.items() if v > 0}


def _net_held(branch_id, variant_id) -> dict[tuple[int | None, int | None], Decimal]:
    """Net held per (batch, location). Location None = held anywhere in the branch."""
    out: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
    for r in StockHoldEvent.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id).values("batch_id", "location_id", "kind").annotate(q=Sum("quantity")):
        out[(r["batch_id"], r["location_id"])] += r["q"] if r["kind"] == "hold" else -r["q"]
    return {k: v for k, v in out.items() if v > 0}


def position(branch_id: int, variant_id: int, *, today: date | None = None, exclude_source: tuple[str, str] | None = None) -> Position:
    """On hand / reserved / held / expired / available for one item at one branch.
    ``exclude_source`` leaves out one document's own reservations (so it can be checked against everyone else's)."""
    today = today or timezone.localdate()
    quants = list(StockQuant.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id).exclude(location__kind="transit").values("batch_id", "location_id", "quantity"))
    on_hand = sum((q["quantity"] for q in quants), ZERO)
    expiry = {k: b.expiry_on for k, b in catalog_sel.batch_facts({q["batch_id"] for q in quants if q["batch_id"]}).items()}
    per_batch: dict[int | None, Decimal] = defaultdict(lambda: ZERO)
    for q in quants:
        per_batch[q["batch_id"]] += q["quantity"]
    reserved, held = _net_reserved(branch_id, variant_id, exclude_source), _net_held(branch_id, variant_id)
    expired = ZERO
    total_available = ZERO
    for b, qty in per_batch.items():
        if b is not None and expiry.get(b) is not None and expiry[b] < today:
            expired += max(qty, ZERO)
            continue
        own_held = sum((v for (hb, _l), v in held.items() if hb == b and b is not None), ZERO)
        total_available += max(qty - own_held - (reserved.get(b, ZERO) if b is not None else ZERO), ZERO)
    any_held = sum((v for (hb, _l), v in held.items() if hb is None), ZERO)
    any_reserved = reserved.get(None, ZERO)
    total_available = max(total_available - any_held - any_reserved, ZERO)
    return Position(on_hand=on_hand, reserved=sum(reserved.values(), ZERO), held=sum(held.values(), ZERO), expired=expired, available=total_available)


def available(branch_id: int, variant_id: int, **kw) -> Decimal:
    return position(branch_id, variant_id, **kw).available


def _check(company: Company, branch: Branch):
    if branch.company_id != company.pk:
        raise ValidationFailure("That branch belongs to a different company.", code="branch_company_mismatch")


@dataclass(frozen=True)
class ReserveIn:
    variant_id: int
    quantity: Decimal | str
    batch_id: int | None = None


def reserve(*, actor, company: Company, branch: Branch, source_type: str, source_id, lines: list[ReserveIn]) -> list[StockReservationEvent]:
    """Reserve available stock for a document. All lines succeed or none does. Calling it again for the same document and
    item reserves only the difference, so a retry never reserves twice."""
    rbac.require_perm(actor, RESERVE, company.pk, branch.pk)
    _check(company, branch)
    source_type, source_id = (source_type or "").strip(), str(source_id or "").strip()
    if not source_type or not source_id:
        raise ValidationFailure("A reservation needs the document it is for.", code="source_required")
    if not lines:
        raise ValidationFailure("Nothing to reserve.", code="no_lines")
    want: dict[tuple[int, int | None], Decimal] = defaultdict(lambda: ZERO)
    for ln in lines:
        want[(ln.variant_id, ln.batch_id)] += _qty(ln.quantity)
    out = []
    with transaction.atomic():
        for vid in sorted({k[0] for k in want}):
            lock_item(branch.pk, vid)
        for (vid, bid), q in sorted(want.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
            if bid is not None:
                b = catalog_sel.batch_facts([bid]).get(bid)
                if b is None or b.variant_id != vid or b.company_id != company.pk:
                    raise ValidationFailure("That batch does not belong to this item.", code="batch_mismatch")
                if b.expiry_on is not None and b.expiry_on < timezone.localdate():
                    raise Conflict("That batch has expired and cannot be reserved.", code="batch_expired")
            have = _own_reserved(branch.pk, vid, bid, source_type, source_id)
            more = q - have
            if more <= 0:
                continue
            left = _available_for(branch.pk, vid, bid)
            if more > left:
                raise Conflict(f"Only {left:f} is available to reserve (you asked for {more:f}). Stock that is reserved, on hold or expired is not available.",
                               code="insufficient_available", extra={"available": f"{left:f}", "requested": f"{more:f}", "variant": vid})
            out.append(StockReservationEvent.objects.unscoped().create(
                company=company, branch=branch, variant_id=vid, batch_id=bid, source_type=source_type, source_id=source_id,
                kind="reserve", quantity=more, created_by=actor))
        if out:
            audit.record(action="inventory.reservation.made", actor=actor, obj=out[0], extra={"source": f"{source_type}:{source_id}", "lines": len(out)})
    return out


def _own_reserved(branch_id, variant_id, batch_id, source_type, source_id) -> Decimal:
    net = ZERO
    for r in StockReservationEvent.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id, batch_id=batch_id,
                                                            source_type=source_type, source_id=source_id).values("kind").annotate(q=Sum("quantity")):
        net += r["q"] if r["kind"] == "reserve" else -r["q"]
    return net


def _available_for(branch_id, variant_id, batch_id) -> Decimal:
    pos = position(branch_id, variant_id)
    if batch_id is None:
        return pos.available
    qty = sum((q["quantity"] for q in StockQuant.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id, batch_id=batch_id)
               .exclude(location__kind="transit").values("quantity")), ZERO)
    held = sum((v for (hb, _l), v in _net_held(branch_id, variant_id).items() if hb == batch_id), ZERO)
    res = _net_reserved(branch_id, variant_id).get(batch_id, ZERO)
    return min(max(qty - held - res, ZERO), pos.available)


def release(*, actor, company: Company, branch: Branch, source_type: str, source_id, reason: str = "") -> int:
    """End every open reservation of a document (the order was cancelled or changed). Returns how many lines were released."""
    rbac.require_perm(actor, RESERVE, company.pk, branch.pk)
    n = 0
    with transaction.atomic():
        keys = StockReservationEvent.objects.unscoped().filter(company=company, branch=branch, source_type=source_type, source_id=str(source_id)).values_list("variant_id", "batch_id").distinct()
        for vid, bid in sorted(keys, key=lambda k: (k[0], k[1] or 0)):
            lock_item(branch.pk, vid)
            open_q = _own_reserved(branch.pk, vid, bid, source_type, str(source_id))
            if open_q > 0:
                StockReservationEvent.objects.unscoped().create(company=company, branch=branch, variant_id=vid, batch_id=bid, source_type=source_type,
                                                                source_id=str(source_id), kind="release", quantity=open_q, created_by=actor)
                n += 1
        if n:
            audit.record(action="inventory.reservation.released", actor=actor, obj=Branch.objects.unscoped().get(pk=branch.pk),
                         extra={"source": f"{source_type}:{source_id}", "reason": (reason or "")[:300]})
    return n


def consume(*, actor, company: Company, branch: Branch, source_type: str, source_id, variant_id: int, quantity: Decimal) -> Decimal:
    """Turn reserved stock into issued stock: ends up to ``quantity`` of the document's reservation. Returns what was ended."""
    left, done = quantity, ZERO
    rows = (StockReservationEvent.objects.unscoped().filter(branch=branch, variant_id=variant_id, source_type=source_type, source_id=str(source_id))
            .values_list("batch_id", flat=True).distinct())
    for bid in sorted(rows, key=lambda b: b or 0):
        open_q = _own_reserved(branch.pk, variant_id, bid, source_type, str(source_id))
        take = min(open_q, left)
        if take > 0:
            StockReservationEvent.objects.unscoped().create(company=company, branch=branch, variant_id=variant_id, batch_id=bid, source_type=source_type,
                                                            source_id=str(source_id), kind="consume", quantity=take, created_by=actor)
            left -= take
            done += take
    return done


def open_reservations(branch_id: int, source_type: str, source_id) -> list[dict]:
    out = []
    keys = StockReservationEvent.objects.unscoped().filter(branch_id=branch_id, source_type=source_type, source_id=str(source_id)).values_list("variant_id", "batch_id").distinct()
    for vid, bid in keys:
        q = _own_reserved(branch_id, vid, bid, source_type, str(source_id))
        if q > 0:
            out.append({"variant": vid, "batch": bid, "quantity": f"{q:f}"})
    return out


def assert_issuable(*, branch_id: int, issued: dict[tuple[int, int | None], Decimal], reserved_for: tuple[str, str] | None = None) -> None:
    """Called by the stock ledger before an issue or transfer-out: stock on hold, or reserved for someone else, cannot leave.
    Cheap when nothing is held or reserved (one existence query per item)."""
    by_variant: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for (vid, _b), q in issued.items():
        by_variant[vid] += q
    for vid in sorted(by_variant):
        if not (StockHoldEvent.objects.unscoped().filter(branch_id=branch_id, variant_id=vid).exists()
                or StockReservationEvent.objects.unscoped().filter(branch_id=branch_id, variant_id=vid).exists()):
            continue
        lock_item(branch_id, vid)
        pos = position(branch_id, vid, exclude_source=reserved_for)
        # Stock still on hand after this issue must cover what is held or reserved for others; expired stock is not protected.
        if by_variant[vid] > pos.available + pos.expired:
            raise Conflict(f"Only {pos.available:f} of this item is free to issue; the rest is on hold or reserved.", code="stock_not_available",
                           extra={"variant": vid, "available": f"{pos.available:f}", "held": f"{pos.held:f}", "reserved": f"{pos.reserved:f}"})
