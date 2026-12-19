"""The stock ledger: the only code that moves quantities (architecture §4.6, constraint C3).

``post_move`` validates a request, then inside ONE transaction: writes the immutable move and lines, updates the
quant projection under row locks, maintains FIFO cost layers, audits at document level and emits an event. It is
idempotent on ``(company, source_type, source_id, kind)``. Corrections are made with ``reverse_move``, never by edit.

Costing is FIFO per (branch, variant). A same-branch transfer is cost-neutral; a cross-branch transfer carries the
consumed layer costs into the receiving branch. Products flagged ``allow_negative_stock`` may go below zero: the
uncovered quantity is costed at the last known cost (flagged ``cost_estimated``) and recorded as a debt layer that
later receipts settle first, so the invariant "sum of layer remaining == quantity on hand" always holds.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core import events
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import audit, numbering, rbac
from apps.inventory.models import StockLayer, StockLayerConsumption, StockMove, StockMoveLine, StockQuant

STOCK_POST = "inventory.stock.post"
STOCK_REVERSE = "inventory.stock.reverse"
STOCK_MOVED = "inventory.stock_moved"
PUBLIC_MOVE_TYPES = {"receipt", "issue", "transfer", "adjustment"}
FOUR = Decimal("0.0001")
ZERO = Decimal(0)


def _q(value: Decimal) -> Decimal:
    return value.quantize(FOUR, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Line:
    variant_id: int
    quantity: Decimal
    from_location_id: int | None = None
    to_location_id: int | None = None
    unit_cost: Decimal | None = None  # required when stock comes in from outside (receipt, adjustment in)
    batch_id: int | None = None


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite():
        raise ValidationFailure(f"{label} must be a finite number.", code=code)
    return d


def _clean_lines(move_type: str, lines: list[Line]) -> list[Line]:
    if not lines:
        raise ValidationFailure("A stock move needs at least one line.", code="no_lines")
    out = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        qty = _dec(ln.quantity, n + "quantity", "bad_quantity")
        if qty <= 0 or qty != _q(qty):
            raise ValidationFailure(n + "quantity must be greater than zero (at most 4 decimals).", code="bad_quantity")
        frm, to = ln.from_location_id, ln.to_location_id
        if frm is None and to is None:
            raise ValidationFailure(n + "a location is required.", code="no_location")
        if frm is not None and frm == to:
            raise ValidationFailure(n + "from and to location are the same.", code="same_location")
        if move_type == "receipt" and (frm is not None or to is None):
            raise ValidationFailure(n + "a receipt only puts stock into a location.", code="leg_not_allowed")
        if move_type == "issue" and (to is not None or frm is None):
            raise ValidationFailure(n + "an issue only takes stock out of a location.", code="leg_not_allowed")
        if move_type == "transfer" and (frm is None or to is None):
            raise ValidationFailure(n + "a transfer needs both locations.", code="leg_not_allowed")
        if move_type == "adjustment" and (frm is None) == (to is None):
            raise ValidationFailure(n + "an adjustment changes exactly one location.", code="leg_not_allowed")
        cost = None
        if frm is None:  # stock appears from outside: its cost must be stated
            if ln.unit_cost is None:
                raise ValidationFailure(n + "a unit cost is required for incoming stock.", code="unit_cost_required")
            cost = _dec(ln.unit_cost, n + "unit cost", "bad_unit_cost")
            if cost < 0:
                raise ValidationFailure(n + "unit cost cannot be negative.", code="bad_unit_cost")
            cost = _q(cost)
        elif ln.unit_cost is not None:
            raise ValidationFailure(n + "cost is set by the ledger for outgoing stock.", code="cost_not_allowed")
        out.append(Line(ln.variant_id, qty, frm, to, cost, ln.batch_id))
    return out


def _hash(move_type: str, branch_id: int, lines: list[Line]) -> str:
    payload = [move_type, branch_id, [[ln.variant_id, f"{ln.quantity:.4f}", ln.from_location_id, ln.to_location_id,
                                       None if ln.unit_cost is None else f"{ln.unit_cost:.4f}", ln.batch_id] for ln in lines]]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def _validate_context(company: Company, branch: Branch, move_type: str, lines: list[Line]):
    rules = catalog_sel.stock_rules({ln.variant_id for ln in lines})
    batch_variant = catalog_sel.batch_variant_ids({ln.batch_id for ln in lines if ln.batch_id})
    loc_ids = {i for ln in lines for i in (ln.from_location_id, ln.to_location_id) if i is not None}
    locs = {x.pk: x for x in StockLocation.objects.unscoped().filter(pk__in=loc_ids)}
    for ln in lines:
        r = rules.get(ln.variant_id)
        if r is None or r.company_id != company.pk:
            raise ValidationFailure("Unknown product variant.", code="unknown_variant")
        if not r.is_goods:
            raise ValidationFailure("Services are not stocked.", code="not_stockable")
        if r.track_batches and ln.batch_id is None:
            raise ValidationFailure("This product is batch tracked: a batch is required.", code="batch_required")
        if not r.track_batches and ln.batch_id is not None:
            raise ValidationFailure("This product is not batch tracked.", code="batch_not_allowed")
        if ln.batch_id is not None and batch_variant.get(ln.batch_id) != ln.variant_id:
            raise ValidationFailure("That batch belongs to a different variant.", code="batch_mismatch")
        for leg, loc_id in (("from", ln.from_location_id), ("to", ln.to_location_id)):
            if loc_id is None:
                continue
            loc = locs.get(loc_id)
            if loc is None or loc.company_id != company.pk:
                raise ValidationFailure("Location belongs to a different company.", code="location_company_mismatch")
            if not loc.is_active:
                raise ValidationFailure(f"Location {loc.code} is inactive.", code="location_inactive")
            cross_ok = move_type == "transfer" and leg == "to"  # only a transfer may land in another branch
            if loc.branch_id != branch.pk and not cross_ok:
                raise ValidationFailure(f"Location {loc.code} is not in this branch.", code="location_branch_mismatch")
    return rules, locs


class _Layers:
    """In-memory view of the FIFO layers of the (branch, variant) pairs a move touches, locked in a fixed order."""

    def __init__(self, pairs):
        self.pos: dict[tuple, list[StockLayer]] = {}
        self.debt: dict[tuple, list[StockLayer]] = {}
        self.last_cost: dict[tuple, Decimal] = {}
        self.dirty: dict[int, StockLayer] = {}
        for key in sorted(pairs):
            rows = list(StockLayer.objects.unscoped().select_for_update().filter(
                branch_id=key[0], variant_id=key[1]).exclude(remaining=0).order_by("received_at", "id"))
            self.pos[key] = [r for r in rows if not r.is_debt]
            self.debt[key] = [r for r in rows if r.is_debt]
            latest = StockLayer.objects.unscoped().filter(branch_id=key[0], variant_id=key[1], is_debt=False).order_by(
                "-received_at", "-id").first()
            self.last_cost[key] = latest.unit_cost if latest else ZERO

    def consume(self, key, qty: Decimal):
        """FIFO. Returns ([(layer, qty, unit_cost)], uncovered_qty)."""
        taken, need = [], qty
        for layer in self.pos[key]:
            if need <= 0:
                break
            if layer.remaining <= 0:
                continue
            q = min(layer.remaining, need)
            layer.remaining -= q
            self.dirty[layer.pk] = layer
            taken.append((layer, q, layer.unit_cost))
            need -= q
        return taken, need


def _insufficient(rule_sku, loc, have, want):
    return Conflict(f"Not enough stock of {rule_sku} at {loc.code}: {have:f} on hand, {want:f} needed.",
                    code="insufficient_stock", extra={"location": loc.code, "on_hand": str(have), "needed": str(want)})


def _lock_quants(company_id, keys, locs):
    """Ensure and lock the quant rows for ``keys`` [(location, variant, batch)] in a deterministic order."""
    missing = [StockQuant(company_id=company_id, branch_id=locs[k[0]].branch_id, location_id=k[0], variant_id=k[1],
                          batch_id=k[2], quantity=ZERO) for k in keys]
    StockQuant.objects.unscoped().bulk_create(missing, ignore_conflicts=True)
    out = {}
    for k in sorted(keys, key=lambda k: (k[0], k[1], k[2] or 0)):
        out[k] = StockQuant.objects.unscoped().select_for_update().get(location_id=k[0], variant_id=k[1], batch_id=k[2])
    return out


def _existing(company_id, source_type, source_id, kind, request_hash):
    ex = StockMove.objects.unscoped().filter(company_id=company_id, source_type=source_type, source_id=source_id,
                                             kind=kind).first()
    if ex is None:
        return None
    if ex.request_hash != request_hash:
        raise Conflict("This document was already posted with different content.", code="idempotency_mismatch")
    return ex


def post_move(*, actor, company: Company, branch: Branch, move_type: str, source_type: str, source_id,
              lines: list[Line], posted_at=None, kind: str = "main", memo: str = "", reserved_for: tuple[str, str] | None = None) -> StockMove:
    """``reserved_for=(source_type, source_id)``: the issue fulfils that document's reservation, so it is not counted as "someone else's"."""
    if move_type not in PUBLIC_MOVE_TYPES:
        raise ValidationFailure(f"Unknown move type {move_type!r}.", code="unknown_move_type")
    source_type, source_id = (source_type or "").strip(), str(source_id or "").strip()
    if not source_type or not source_id:
        raise ValidationFailure("Every stock move needs the reference of the document that caused it.", code="source_required")
    rbac.require_perm(actor, STOCK_POST, company.pk, branch.pk)
    lines = _clean_lines(move_type, lines)
    h = _hash(move_type, branch.pk, lines)
    if (ex := _existing(company.pk, source_type, source_id, kind, h)) is not None:
        return ex
    try:
        with transaction.atomic():
            return _post(actor, company, branch, move_type, source_type, source_id, kind, h, lines,
                         posted_at or timezone.now(), memo, reserved_for)
    except IntegrityError as e:
        if "uniq_move_per_source" in str(e) and (ex := _existing(company.pk, source_type, source_id, kind, h)):
            return ex  # a concurrent identical request won the race
        raise


def _guard_holds(company, branch, lines, locs, reserved_for) -> None:
    """Stock on hold or reserved for another document cannot leave the branch (sale, issue, transfer out)."""
    from apps.inventory.services import availability
    issued: dict = {}
    for ln in lines:
        frm, to = locs.get(ln.from_location_id), locs.get(ln.to_location_id)
        if frm is not None and (to is None or to.branch_id != frm.branch_id):
            issued[(ln.variant_id, ln.batch_id)] = issued.get((ln.variant_id, ln.batch_id), ZERO) + ln.quantity
    if issued:
        availability.assert_issuable(branch_id=branch.pk, issued=issued, reserved_for=reserved_for)


def _post(actor, company, branch, move_type, source_type, source_id, kind, h, lines, posted_at, memo, reserved_for=None) -> StockMove:
    rules, locs = _validate_context(company, branch, move_type, lines)
    _guard_holds(company, branch, lines, locs, reserved_for)
    move = StockMove.objects.unscoped().create(
        company=company, branch=branch, reference=numbering.allocate(company=company, doc_type="stock_move", branch=branch),
        move_type=move_type, source_type=source_type, source_id=source_id, kind=kind, request_hash=h, memo=memo[:500],
        posted_at=posted_at, created_by=actor)
    keys = {(ln.from_location_id, ln.variant_id, ln.batch_id) for ln in lines if ln.from_location_id} | \
           {(ln.to_location_id, ln.variant_id, ln.batch_id) for ln in lines if ln.to_location_id}
    quants = _lock_quants(company.pk, keys, locs)
    pairs = set()
    for ln in lines:
        for loc_id in (ln.from_location_id, ln.to_location_id):
            if loc_id:
                pairs.add((locs[loc_id].branch_id, ln.variant_id))
    layers = _Layers(pairs)
    sku = catalog_sel.variant_skus({ln.variant_id for ln in lines})

    for no, ln in enumerate(lines, 1):
        r = rules[ln.variant_id]
        frm = locs.get(ln.from_location_id)
        to = locs.get(ln.to_location_id)
        parts: list[tuple[Decimal, Decimal, object]] = []  # (qty, unit_cost, source layer or None)
        debt_qty, estimated, touched = ZERO, False, False
        if frm is not None:
            q = quants[(frm.pk, ln.variant_id, ln.batch_id)]
            if q.quantity - ln.quantity < 0 and not r.allow_negative:
                raise _insufficient(sku[ln.variant_id], frm, q.quantity, ln.quantity)
            q.quantity -= ln.quantity
            key = (frm.branch_id, ln.variant_id)
            if to is not None and to.branch_id == frm.branch_id:
                # same-branch transfer: cost-neutral, layers untouched; the line records the average cost for information
                pos = [x for x in layers.pos[key] if x.remaining > 0]
                total = sum((x.remaining for x in pos), ZERO)
                unit_cost = _q(sum((x.remaining * x.unit_cost for x in pos), ZERO) / total) if total else layers.last_cost[key]
                cost_amount = _q(unit_cost * ln.quantity)
                parts = []
            else:
                taken, uncovered = layers.consume(key, ln.quantity)
                parts = [(tq, cost, layer) for layer, tq, cost in taken]
                if uncovered > 0:
                    if not r.allow_negative:  # defensive: layers only fall short when negative stock is allowed
                        raise _insufficient(sku[ln.variant_id], frm, q.quantity + ln.quantity, ln.quantity)
                    parts.append((uncovered, layers.last_cost[key], None))
                    debt_qty, estimated, touched = uncovered, True, True
                cost_amount = _q(sum((p[0] * p[1] for p in parts), ZERO))
                unit_cost = _q(cost_amount / ln.quantity)
        else:
            unit_cost = ln.unit_cost
            cost_amount = _q(ln.quantity * unit_cost)
            parts = [(ln.quantity, unit_cost, None)]
        if to is not None:
            quants[(to.pk, ln.variant_id, ln.batch_id)].quantity += ln.quantity
        # In-leg cost layers (not for same-branch moves, which are cost-neutral). Debt is settled in memory first so the
        # line can be inserted once, with its final flags (ledger rows are append-only).
        new_layers: list[tuple[Decimal, Decimal, object]] = []
        if to is not None and (frm is None or frm.branch_id != to.branch_id):
            key = (to.branch_id, ln.variant_id)
            for pq, cost, src_layer in parts:
                left = pq
                for d in layers.debt[key]:
                    if left <= 0:
                        break
                    if d.remaining < 0:
                        absorb = min(-d.remaining, left)
                        d.remaining += absorb
                        layers.dirty[d.pk] = d
                        left -= absorb
                        touched = True
                if left > 0:
                    new_layers.append((left, cost, src_layer))

        row = StockMoveLine.objects.unscoped().create(
            move=move, line_no=no, variant_id=ln.variant_id, batch_id=ln.batch_id, from_location=frm, to_location=to,
            quantity=ln.quantity, unit_cost=unit_cost, cost_amount=cost_amount, cost_estimated=estimated,
            touched_debt=touched)
        if frm is not None:
            for tq, cost, layer in parts:
                if layer is not None:
                    StockLayerConsumption.objects.unscoped().create(line=row, layer=layer, quantity=tq, unit_cost=cost)
            if debt_qty > 0:
                d = StockLayer.objects.unscoped().create(
                    company_id=company.pk, branch_id=frm.branch_id, variant_id=ln.variant_id, received_at=posted_at,
                    unit_cost=layers.last_cost[(frm.branch_id, ln.variant_id)], quantity_in=debt_qty,
                    remaining=-debt_qty, is_debt=True, source_line=row)
                layers.debt[(frm.branch_id, ln.variant_id)].append(d)
        for left, cost, src_layer in new_layers:
            key = (to.branch_id, ln.variant_id)
            nl = StockLayer.objects.unscoped().create(
                company_id=company.pk, branch_id=to.branch_id, variant_id=ln.variant_id,
                received_at=src_layer.received_at if src_layer is not None else posted_at, unit_cost=cost,
                quantity_in=left, remaining=left, source_line=row)
            layers.pos[key].append(nl)
            layers.last_cost[key] = cost

    for layer in layers.dirty.values():
        layer.save(update_fields=["remaining"])
    for q in quants.values():
        q.save(update_fields=["quantity", "updated_at"])
    audit.record(action="inventory.move.posted", actor=actor, obj=move,
                 after={"reference": move.reference, "move_type": move_type, "source_type": source_type,
                        "source_id": source_id, "lines": len(lines)})
    if reserved_for is not None:
        from apps.inventory.services import availability
        for vid, q in {(ln.variant_id): sum((x.quantity for x in lines if x.variant_id == ln.variant_id and x.from_location_id), ZERO) for ln in lines}.items():
            if q > 0:
                availability.consume(actor=actor, company=company, branch=branch, source_type=reserved_for[0], source_id=reserved_for[1], variant_id=vid, quantity=q)
    events.emit(STOCK_MOVED, {"move_id": move.pk, "company_id": company.pk, "branch_id": branch.pk,
                              "move_type": move_type, "source_type": source_type, "source_id": source_id})
    return move


def stock_value(branch_id: int, variant_id: int | None = None) -> Decimal:
    """Value of stock on hand at cost: sum(remaining x unit cost) over the branch's layers."""
    qs = StockLayer.objects.unscoped().filter(branch_id=branch_id)
    if variant_id is not None:
        qs = qs.filter(variant_id=variant_id)
    return _q(sum((r * c for r, c in qs.values_list("remaining", "unit_cost")), ZERO))


def reverse_move(*, actor, move: StockMove, reason: str) -> StockMove:
    """Undo a posted move by posting its mirror image. Exact: consumed layers are restored, created layers removed."""
    rbac.require_perm(actor, STOCK_REVERSE, move.company_id, move.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse a stock move.", code="reason_required")
    if move.move_type == "reversal":
        raise Conflict("A reversal cannot itself be reversed; post a new move instead.", code="cannot_reverse_reversal")
    with transaction.atomic():
        StockMove.objects.unscoped().select_for_update().get(pk=move.pk)  # serialise concurrent reversals
        if StockMove.objects.unscoped().filter(reverses=move).exists():
            raise Conflict("This move has already been reversed.", code="already_reversed")
        orig = list(StockMoveLine.objects.unscoped().filter(move=move).select_related("from_location", "to_location")
                    .order_by("line_no"))
        if any(ln.cost_estimated or ln.touched_debt for ln in orig):
            raise Conflict("This move involved negative stock and cannot be reversed automatically.",
                           code="reversal_unsupported")
        rules = catalog_sel.stock_rules({ln.variant_id for ln in orig})
        sku = catalog_sel.variant_skus({ln.variant_id for ln in orig})
        locs = {}
        for ln in orig:
            for loc in (ln.from_location, ln.to_location):
                if loc is not None:
                    locs[loc.pk] = loc
        keys = {(ln.to_location_id, ln.variant_id, ln.batch_id) for ln in orig if ln.to_location_id} | \
               {(ln.from_location_id, ln.variant_id, ln.batch_id) for ln in orig if ln.from_location_id}
        quants = _lock_quants(move.company_id, keys, locs)
        line_ids = [ln.pk for ln in orig]
        consumed = defaultdict(list)
        for c in StockLayerConsumption.objects.unscoped().filter(line_id__in=line_ids).select_related("layer"):
            consumed[c.line_id].append(c)
        created = defaultdict(list)
        for ly in StockLayer.objects.unscoped().filter(source_line_id__in=line_ids, is_debt=False):
            created[ly.source_line_id].append(ly)
        layer_ids = sorted({c.layer_id for cs in consumed.values() for c in cs} | {ly.pk for ls in created.values() for ly in ls})
        layer_rows = {ly.pk: ly for ly in StockLayer.objects.unscoped().select_for_update().filter(pk__in=layer_ids).order_by("pk")}

        # layers first: a created layer that was partly issued means the stock has already been used
        for ln in orig:
            for ly in created[ln.pk]:
                if layer_rows[ly.pk].remaining < ly.quantity_in:
                    raise Conflict("Some of this stock has already been used; reverse the later movements first.",
                                   code="stock_already_used")
        for ln in orig:
            for ly in created[ln.pk]:
                layer_rows[ly.pk].remaining -= ly.quantity_in
            for c in consumed[ln.pk]:
                layer_rows[c.layer_id].remaining += c.quantity
        for ln in orig:  # then quantities: the mirror image of each leg
            if ln.to_location_id:
                q = quants[(ln.to_location_id, ln.variant_id, ln.batch_id)]
                if q.quantity - ln.quantity < 0 and not rules[ln.variant_id].allow_negative:
                    raise _insufficient(sku[ln.variant_id], locs[ln.to_location_id], q.quantity, ln.quantity)
                q.quantity -= ln.quantity
            if ln.from_location_id:
                quants[(ln.from_location_id, ln.variant_id, ln.batch_id)].quantity += ln.quantity
        branch = Branch.objects.unscoped().get(pk=move.branch_id)
        rev = StockMove.objects.unscoped().create(
            company_id=move.company_id, branch=branch,
            reference=numbering.allocate(company=move.company, doc_type="stock_move", branch=branch),
            move_type="reversal", source_type="stock_move_reversal", source_id=str(move.pk), kind="main",
            request_hash=hashlib.sha256(f"reversal:{move.pk}".encode()).hexdigest(), reverses=move,
            memo=reason.strip()[:500], posted_at=timezone.now(), created_by=actor)
        for ln in orig:
            StockMoveLine.objects.unscoped().create(
                move=rev, line_no=ln.line_no, variant_id=ln.variant_id, batch_id=ln.batch_id, from_location=ln.to_location,
                to_location=ln.from_location, quantity=ln.quantity, unit_cost=ln.unit_cost, cost_amount=ln.cost_amount)
        for ly in layer_rows.values():
            ly.save(update_fields=["remaining"])
        for q in quants.values():
            q.save(update_fields=["quantity", "updated_at"])
        audit.record(action="inventory.move.reversed", actor=actor, obj=rev,
                     after={"reference": rev.reference, "reverses": move.reference}, extra={"reason": reason.strip()[:500]})
        events.emit(STOCK_MOVED, {"move_id": rev.pk, "company_id": move.company_id, "branch_id": move.branch_id,
                                  "move_type": "reversal", "source_type": "stock_move_reversal", "source_id": str(move.pk)})
        return rev


def verify_projection(company_id: int | None = None) -> list[dict]:
    """Compare the projections with the ledger. Returns a list of drifts (empty = healthy)."""
    lines = StockMoveLine.objects.unscoped()
    quants = StockQuant.objects.unscoped()
    if company_id is not None:
        lines = lines.filter(move__company_id=company_id)
        quants = quants.filter(company_id=company_id)
    ledger: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
    for loc, var, bat, total in lines.filter(to_location__isnull=False).values_list("to_location", "variant", "batch").annotate(t=Sum("quantity")):
        ledger[(loc, var, bat)] += total
    for loc, var, bat, total in lines.filter(from_location__isnull=False).values_list("from_location", "variant", "batch").annotate(t=Sum("quantity")):
        ledger[(loc, var, bat)] -= total
    proj = {(q.location_id, q.variant_id, q.batch_id): q.quantity for q in quants}
    drift = []
    for key in sorted(set(ledger) | set(proj), key=lambda k: tuple(x or 0 for x in k)):
        if ledger.get(key, ZERO) != proj.get(key, ZERO):
            drift.append({"kind": "quant_mismatch", "location_id": key[0], "variant_id": key[1], "batch_id": key[2],
                          "ledger": ledger.get(key, ZERO), "projection": proj.get(key, ZERO)})
    by_bv: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
    for q in quants:
        by_bv[(q.branch_id, q.variant_id)] += q.quantity
    layers = StockLayer.objects.unscoped()
    if company_id is not None:
        layers = layers.filter(company_id=company_id)
    lay: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
    for b, v, rem in layers.values_list("branch_id", "variant_id", "remaining"):
        lay[(b, v)] += rem
    for key in sorted(set(by_bv) | set(lay)):
        if by_bv.get(key, ZERO) != lay.get(key, ZERO):
            drift.append({"kind": "layer_mismatch", "branch_id": key[0], "variant_id": key[1],
                          "quantity": by_bv.get(key, ZERO), "layers": lay.get(key, ZERO)})
    return drift
