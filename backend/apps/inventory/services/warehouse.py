"""Warehouse operations: stock transfers and cycle counts.

A transfer moves stock between locations of one branch through the ledger (cost-neutral) and is undone only by a reversal.
A cycle count freezes what the system expects in one location, takes the counted quantities, and turns the differences into
an ordinary stock adjustment that goes through the approval ladder. Nothing here changes stock directly.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.models import (
    CycleCount,
    CycleCountLine,
    StockLayer,
    StockQuant,
    StockTransfer,
    StockTransferLine,
)
from apps.inventory.models.warehouse import TRANSFER_REASONS
from apps.inventory.services import adjustments as adj
from apps.inventory.services import ledger

ZERO = Decimal(0)
T_VIEW, T_CREATE = "inventory.transfer.view", "inventory.transfer.create"
C_VIEW, C_MANAGE = "inventory.count.view", "inventory.count.manage"
REASONS = {r for r, _ in TRANSFER_REASONS}
MAX_LINES = 500


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite():
        raise ValidationFailure(f"{label} must be a finite number.", code=code)
    return d.quantize(Decimal("0.0001"))


def _check_branch(company: Company, branch: Branch):
    if branch.company_id != company.pk:
        raise ValidationFailure("Branch does not belong to the company.", code="company_mismatch")


# ---- transfers ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class TransferLineIn:
    variant_id: int
    from_location_id: int
    to_location_id: int
    quantity: Decimal | str
    batch_id: int | None = None


def create_transfer(*, actor, company: Company, branch: Branch, client_key: str, reason_code: str, memo: str = "",
                    lines: list[TransferLineIn]) -> tuple[StockTransfer, bool]:
    """Returns ``(transfer, created)``. The same client_key with the same lines returns the same transfer."""
    rbac.require_perm(actor, T_CREATE, company.pk, branch.pk)
    _check_branch(company, branch)
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if reason_code not in REASONS:
        raise ValidationFailure("Choose a reason for the transfer.", code="bad_reason")
    memo = (memo or "").strip()[:500]
    if reason_code == "other" and not memo:
        raise ValidationFailure("Explain the transfer in the memo.", code="memo_required")
    if not lines:
        raise ValidationFailure("A transfer needs at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per transfer.", code="too_many_lines")
    clean = []
    for i, ln in enumerate(lines, 1):
        qty = _dec(ln.quantity, f"Line {i}: quantity", "bad_quantity")
        if qty <= 0:
            raise ValidationFailure(f"Line {i}: quantity must be above zero.", code="bad_quantity")
        if ln.from_location_id == ln.to_location_id:
            raise ValidationFailure(f"Line {i}: the two locations are the same.", code="same_location")
        clean.append(TransferLineIn(ln.variant_id, ln.from_location_id, ln.to_location_id, qty, ln.batch_id))
    locs = {x.pk: x for x in StockLocation.objects.unscoped().filter(pk__in={i for ln in clean for i in (ln.from_location_id, ln.to_location_id)})}
    for ln in clean:
        for lid in (ln.from_location_id, ln.to_location_id):
            loc = locs.get(lid)
            if loc is None or loc.company_id != company.pk:
                raise ValidationFailure("Location belongs to a different company.", code="location_company_mismatch")
            if loc.branch_id != branch.pk:
                raise ValidationFailure(f"Location {loc.code} is not in this branch. Use a branch-to-branch transfer for that.", code="location_branch_mismatch")
    h = hashlib.sha256(json.dumps([branch.pk, reason_code, memo, [[c.variant_id, c.from_location_id, c.to_location_id, str(c.quantity), c.batch_id] for c in clean]],
                                  separators=(",", ":")).encode()).hexdigest()
    if (ex := StockTransfer.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        return _replay(ex, h)
    try:
        with transaction.atomic():
            move = ledger.post_move(
                actor=actor, company=company, branch=branch, move_type="transfer", source_type="stock_transfer", source_id=key, memo=memo or reason_code,
                lines=[ledger.Line(variant_id=c.variant_id, quantity=c.quantity, from_location_id=c.from_location_id, to_location_id=c.to_location_id,
                                   batch_id=c.batch_id) for c in clean])
            t = StockTransfer.objects.unscoped().create(
                company=company, branch=branch, reference=numbering.allocate(company=company, doc_type="stock_transfer", branch=branch), client_key=key,
                request_hash=h, reason_code=reason_code, memo=memo, move=move, created_by=actor)
            StockTransferLine.objects.unscoped().bulk_create([
                StockTransferLine(transfer=t, line_no=i, variant_id=c.variant_id, batch_id=c.batch_id, from_location_id=c.from_location_id,
                                  to_location_id=c.to_location_id, quantity=c.quantity) for i, c in enumerate(clean, 1)])
            audit.record(action="inventory.transfer.posted", actor=actor, obj=t, after={"reference": t.reference, "reason": reason_code, "lines": len(clean), "move": move.reference})
    except IntegrityError:
        if (ex := StockTransfer.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
            return _replay(ex, h)  # a concurrent identical request won the race
        raise
    return t, True


def _replay(t: StockTransfer, h: str) -> tuple[StockTransfer, bool]:
    if t.request_hash != h:
        raise Conflict("That client key was already used for a different transfer.", code="key_reused")
    return t, False


def reverse_transfer(*, actor, transfer: StockTransfer, reason: str) -> StockTransfer:
    """Put the stock back exactly where it was. Fails if the stock has since gone from the new location."""
    rbac.require_perm(actor, T_CREATE, transfer.company_id, transfer.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to reverse a transfer.", code="reason_required")
    with transaction.atomic():
        t = StockTransfer.objects.unscoped().select_for_update().get(pk=transfer.pk)
        if t.status == "reversed":
            raise Conflict("This transfer has already been reversed.", code="already_reversed")
        ledger.reverse_move(actor=actor, move=t.move, reason=reason)
        t.status, t.reversed_reason = "reversed", reason
        t.save(update_fields=["status", "reversed_reason"])
        audit.record(action="inventory.transfer.reversed", actor=actor, obj=t, extra={"reason": reason})
    return t


# ---- cycle counts ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CountIn:
    variant_id: int
    counted: Decimal | str
    batch_id: int | None = None


def _quants(location_id: int) -> dict[tuple, Decimal]:
    rows = StockQuant.objects.unscoped().filter(location_id=location_id).exclude(quantity=0)
    return {(q.variant_id, q.batch_id): q.quantity for q in rows}


def open_count(*, actor, company: Company, branch: Branch, location: StockLocation, client_key: str, blind: bool = True,
               memo: str = "") -> tuple[CycleCount, bool]:
    rbac.require_perm(actor, C_MANAGE, company.pk, branch.pk)
    _check_branch(company, branch)
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if (ex := CycleCount.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        if ex.location_id != location.pk:
            raise Conflict("That client key was already used for a different count.", code="key_reused")
        return ex, False
    if location.company_id != company.pk or location.branch_id != branch.pk:
        raise ValidationFailure("That location is not in this branch.", code="location_branch_mismatch")
    if not location.is_active:
        raise ValidationFailure(f"Location {location.code} is inactive.", code="location_inactive")
    try:
        with transaction.atomic():
            if CycleCount.objects.unscoped().filter(location=location, status="open").exists():
                raise Conflict(f"Location {location.code} already has an open count. Finish or cancel it first.", code="count_already_open")
            snap = _quants(location.pk)
            if len(snap) > 1000:
                raise ValidationFailure("This location holds more than 1000 lines of stock; count a smaller location.", code="too_many_lines")
            skus = catalog_sel.variant_skus({v for v, _ in snap})
            order = sorted(snap, key=lambda k: (skus.get(k[0], ""), k[1] or 0))
            c = CycleCount.objects.unscoped().create(
                company=company, branch=branch, location=location, client_key=key, blind=blind, memo=(memo or "").strip()[:500], created_by=actor,
                reference=numbering.allocate(company=company, doc_type="cycle_count", branch=branch))
            CycleCountLine.objects.unscoped().bulk_create([
                CycleCountLine(count=c, line_no=i, variant_id=v, batch_id=b, expected=snap[(v, b)]) for i, (v, b) in enumerate(order, 1)])
            audit.record(action="inventory.count.opened", actor=actor, obj=c, after={"reference": c.reference, "location": location.code, "lines": len(order)})
    except IntegrityError:
        if (ex := CycleCount.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
            return ex, False
        raise Conflict(f"Location {location.code} already has an open count. Finish or cancel it first.", code="count_already_open") from None
    return c, True


def _open(count: CycleCount) -> CycleCount:
    c = CycleCount.objects.unscoped().select_for_update().get(pk=count.pk)
    if c.status != "open":
        raise Conflict(f"This count is {c.status}.", code="count_not_open")
    return c


def enter_counts(*, actor, count: CycleCount, entries: list[CountIn]) -> CycleCount:
    """Record counted quantities. An item that was not expected on the shelf is added with an expected quantity of zero."""
    rbac.require_perm(actor, C_MANAGE, count.company_id, count.branch_id)
    if not entries:
        raise ValidationFailure("Nothing to record.", code="no_entries")
    with transaction.atomic():
        c = _open(count)
        lines = {(x.variant_id, x.batch_id): x for x in CycleCountLine.objects.unscoped().filter(count=c)}
        rules = catalog_sel.stock_rules({e.variant_id for e in entries})
        nxt = max((x.line_no for x in lines.values()), default=0)
        for e in entries:
            qty = _dec(e.counted, "Counted quantity", "bad_quantity")
            if qty < 0:
                raise ValidationFailure("A counted quantity cannot be negative.", code="bad_quantity")
            line = lines.get((e.variant_id, e.batch_id))
            if line is None:
                r = rules.get(e.variant_id)
                if r is None or r.company_id != c.company_id:
                    raise ValidationFailure("Unknown product variant.", code="unknown_variant")
                if not r.is_goods:
                    raise ValidationFailure("Services are not stocked.", code="not_stockable")
                if r.track_batches and e.batch_id is None:
                    raise ValidationFailure("This product is batch tracked: a batch is required.", code="batch_required")
                if not r.track_batches and e.batch_id is not None:
                    raise ValidationFailure("This product is not batch tracked.", code="batch_not_allowed")
                nxt += 1
                line = CycleCountLine.objects.unscoped().create(count=c, line_no=nxt, variant_id=e.variant_id, batch_id=e.batch_id, expected=ZERO)
                lines[(e.variant_id, e.batch_id)] = line
            line.counted = qty
            line.save(update_fields=["counted"])
    return c


def moved_since_opening(count: CycleCount) -> list[tuple[int, int | None]]:
    """Items whose quantity in the location is no longer what the count expected (stock moved while counting)."""
    now = _quants(count.location_id)
    exp = {(x.variant_id, x.batch_id): x.expected for x in CycleCountLine.objects.unscoped().filter(count=count)}
    return sorted((k for k in set(now) | set(exp) if now.get(k, ZERO) != exp.get(k, ZERO)), key=lambda k: (k[0], k[1] or 0))


def refresh_moved(*, actor, count: CycleCount) -> int:
    """Re-freeze the expected quantity of every item that moved while counting, and clear its counted quantity so it is counted again."""
    rbac.require_perm(actor, C_MANAGE, count.company_id, count.branch_id)
    with transaction.atomic():
        c = _open(count)
        moved = moved_since_opening(c)
        now = _quants(c.location_id)
        lines = {(x.variant_id, x.batch_id): x for x in CycleCountLine.objects.unscoped().filter(count=c)}
        nxt = max((x.line_no for x in lines.values()), default=0)
        for k in moved:
            if k in lines:
                lines[k].expected, lines[k].counted = now.get(k, ZERO), None
                lines[k].save(update_fields=["expected", "counted"])
            else:
                nxt += 1
                CycleCountLine.objects.unscoped().create(count=c, line_no=nxt, variant_id=k[0], batch_id=k[1], expected=now[k])
        if moved:
            audit.record(action="inventory.count.refreshed", actor=actor, obj=c, extra={"items": len(moved)})
    return len(moved)


def _gain_cost(branch_id: int, variant_id: int) -> Decimal | None:
    latest = StockLayer.objects.unscoped().filter(branch_id=branch_id, variant_id=variant_id, is_debt=False).order_by("-received_at", "-id").first()
    return latest.unit_cost if latest else None


def finish_count(*, actor, count: CycleCount, note: str = "") -> CycleCount:
    """Compare counted with expected. Differences become one stock adjustment, submitted for approval; no difference closes the count."""
    rbac.require_perm(actor, C_MANAGE, count.company_id, count.branch_id)
    with transaction.atomic():
        c = _open(count)
        lines = list(CycleCountLine.objects.unscoped().filter(count=c).order_by("line_no"))
        missing = [x for x in lines if x.counted is None]
        if missing:
            raise ValidationFailure(f"{len(missing)} item(s) have not been counted yet. Enter 0 for anything that is not on the shelf.", code="uncounted_lines")
        if moved_since_opening(c):
            raise Conflict("Stock moved in this location while it was being counted. Use refresh to re-count the moved items.", code="stock_moved")
        adj_lines = []
        for x in lines:
            delta = x.counted - x.expected
            if delta == 0:
                continue
            cost = None
            if delta > 0:
                cost = _gain_cost(c.branch_id, x.variant_id)
                if cost is None:
                    raise ValidationFailure("More than expected was counted for an item that has never been received, so it has no cost. Record it as found stock with a cost instead.",
                                            code="no_cost_for_gain")
            adj_lines.append(adj.AdjLineIn(x.variant_id, c.location_id, delta, cost, x.batch_id))
        c.closing_note, c.closed_at, c.status = (note or "").strip()[:500], timezone.now(), "closed"
        if adj_lines:
            company, branch = Company.objects.unscoped().get(pk=c.company_id), Branch.objects.unscoped().get(pk=c.branch_id)
            a = adj.create_adjustment(actor=actor, company=company, branch=branch, reason_code="count_correction", memo=f"Cycle count {c.reference}", lines=adj_lines)
            adj.submit_adjustment(actor=actor, adjustment=a)  # fails closed when no approval policy covers it
            c.adjustment = a
        with status_change(actor, 'cycle count closed'):
            c.save(update_fields=["closing_note", "closed_at", "status", "adjustment"])
        audit.record(action="inventory.count.closed", actor=actor, obj=c,
                     extra={"variances": len(adj_lines), "adjustment": c.adjustment.reference if c.adjustment_id else ""})
    return c


def cancel_count(*, actor, count: CycleCount, reason: str) -> CycleCount:
    rbac.require_perm(actor, C_MANAGE, count.company_id, count.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to cancel a count.", code="reason_required")
    with transaction.atomic():
        c = _open(count)
        c.status, c.closing_note, c.closed_at = "cancelled", reason, timezone.now()
        with status_change(actor, reason):
            c.save(update_fields=["status", "closing_note", "closed_at"])
        audit.record(action="inventory.count.cancelled", actor=actor, obj=c, extra={"reason": reason})
    return c


# ---- stock sent between branches ------------------------------------------------------------------------------------
from apps.inventory.models import BranchTransfer, BranchTransferLine, BranchTransferReceipt  # noqa: E402

B_VIEW, B_SHIP, B_RECEIVE = "inventory.branchtransfer.view", "inventory.branchtransfer.ship", "inventory.branchtransfer.receive"


@dataclass(frozen=True)
class ShipLineIn:
    variant_id: int
    from_location_id: int
    quantity: Decimal | str
    batch_id: int | None = None


@dataclass(frozen=True)
class ReceiveIn:
    line_no: int
    quantity: Decimal | str
    location_id: int


def ship_transfer(*, actor, company: Company, from_branch: Branch, to_branch: Branch, transit_location: StockLocation, client_key: str, memo: str = "",
                  lines: list[ShipLineIn]) -> tuple[BranchTransfer, bool]:
    """Send stock to another branch. It leaves the source bins now and waits in the receiving branch's transit location."""
    rbac.require_perm(actor, B_SHIP, company.pk, from_branch.pk)
    if from_branch.company_id != company.pk or to_branch.company_id != company.pk:
        raise ValidationFailure("Both branches must belong to the company.", code="company_mismatch")
    if from_branch.pk == to_branch.pk:
        raise ValidationFailure("Choose a different branch to send to. Use a stock transfer inside one branch.", code="same_branch")
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if not lines:
        raise ValidationFailure("Add at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per transfer.", code="too_many_lines")
    t = transit_location
    if t.company_id != company.pk or t.branch_id != to_branch.pk or t.kind != StockLocation.TRANSIT or not t.is_active:
        raise ValidationFailure("Choose an active in-transit location of the receiving branch.", code="bad_transit_location")
    clean = []
    for i, ln in enumerate(lines, 1):
        qty = _dec(ln.quantity, f"Line {i}: quantity", "bad_quantity")
        if qty <= 0:
            raise ValidationFailure(f"Line {i}: quantity must be above zero.", code="bad_quantity")
        clean.append(ShipLineIn(ln.variant_id, ln.from_location_id, qty, ln.batch_id))
    h = hashlib.sha256(json.dumps([from_branch.pk, to_branch.pk, t.pk, memo.strip(), [[c.variant_id, c.from_location_id, str(c.quantity), c.batch_id] for c in clean]],
                                  separators=(",", ":")).encode()).hexdigest()
    if (ex := BranchTransfer.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        return _replay_branch(ex, h)
    try:
        with transaction.atomic():
            move = ledger.post_move(
                actor=actor, company=company, branch=from_branch, move_type="transfer", source_type="branch_transfer_out", source_id=key,
                memo=memo.strip()[:500] or "Sent to another branch",
                lines=[ledger.Line(variant_id=c.variant_id, quantity=c.quantity, from_location_id=c.from_location_id, to_location_id=t.pk, batch_id=c.batch_id) for c in clean])
            bt = BranchTransfer.objects.unscoped().create(
                company=company, from_branch=from_branch, to_branch=to_branch, transit_location=t, client_key=key, request_hash=h, memo=memo.strip()[:500],
                ship_move=move, shipped_by=actor, reference=numbering.allocate(company=company, doc_type="branch_transfer", branch=from_branch))
            BranchTransferLine.objects.unscoped().bulk_create([
                BranchTransferLine(transfer=bt, line_no=i, variant_id=c.variant_id, batch_id=c.batch_id, from_location_id=c.from_location_id, quantity=c.quantity)
                for i, c in enumerate(clean, 1)])
            audit.record(action="inventory.branch_transfer.shipped", actor=actor, obj=bt,
                         after={"reference": bt.reference, "from": from_branch.code, "to": to_branch.code, "lines": len(clean), "move": move.reference})
    except IntegrityError:
        if (ex := BranchTransfer.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
            return _replay_branch(ex, h)
        raise
    return bt, True


def _replay_branch(bt: BranchTransfer, h: str) -> tuple[BranchTransfer, bool]:
    if bt.request_hash != h:
        raise Conflict("That client key was already used for a different transfer.", code="key_reused")
    return bt, False


def receive_transfer(*, actor, transfer: BranchTransfer, client_key: str, entries: list[ReceiveIn]) -> tuple[BranchTransfer, bool]:
    """Book what arrived into bins of the receiving branch. Partial receipts are fine; the transfer completes when every line is in."""
    rbac.require_perm(actor, B_RECEIVE, transfer.company_id, transfer.to_branch_id)
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if not entries:
        raise ValidationFailure("Nothing to receive.", code="no_entries")
    with transaction.atomic():
        bt = BranchTransfer.objects.unscoped().select_for_update().get(pk=transfer.pk)
        if BranchTransferReceipt.objects.unscoped().filter(transfer=bt, client_key=key).exists():
            return bt, False  # the same receiving round, sent again
        if bt.status != "in_transit":
            raise Conflict("This transfer has already been received.", code="already_received")
        lines = {x.line_no: x for x in BranchTransferLine.objects.unscoped().select_for_update().filter(transfer=bt)}
        locs = {x.pk: x for x in StockLocation.objects.unscoped().filter(pk__in={e.location_id for e in entries})}
        todo: dict[int, Decimal] = {}
        for e in entries:
            ln = lines.get(e.line_no)
            if ln is None:
                raise ValidationFailure(f"There is no line {e.line_no} on this transfer.", code="unknown_line")
            qty = _dec(e.quantity, f"Line {e.line_no}: quantity", "bad_quantity")
            if qty <= 0:
                raise ValidationFailure(f"Line {e.line_no}: quantity must be above zero.", code="bad_quantity")
            loc = locs.get(e.location_id)
            if loc is None or loc.company_id != bt.company_id or loc.branch_id != bt.to_branch_id or not loc.is_active:
                raise ValidationFailure("Put the stock into an active location of the receiving branch.", code="bad_location")
            if loc.pk == bt.transit_location_id:
                raise ValidationFailure("Choose a bin, not the in-transit location.", code="bad_location")
            todo[ln.line_no] = todo.get(ln.line_no, ZERO) + qty
            if todo[ln.line_no] > ln.quantity - ln.received:
                raise ValidationFailure(f"Line {e.line_no}: only {ln.quantity - ln.received:f} is still to be received.", code="over_receipt")
        branch = Branch.objects.unscoped().get(pk=bt.to_branch_id)
        company = Company.objects.unscoped().get(pk=bt.company_id)
        move = ledger.post_move(
            actor=actor, company=company, branch=branch, move_type="transfer", source_type="branch_transfer_in", source_id=f"{bt.pk}:{key}",
            memo=f"Received {bt.reference}",
            lines=[ledger.Line(variant_id=lines[e.line_no].variant_id, quantity=_dec(e.quantity, "quantity", "bad_quantity"), from_location_id=bt.transit_location_id,
                               to_location_id=e.location_id, batch_id=lines[e.line_no].batch_id) for e in entries])
        for e in entries:
            q = _dec(e.quantity, "quantity", "bad_quantity")
            ln = lines[e.line_no]
            ln.received += q
            BranchTransferReceipt.objects.unscoped().create(transfer=bt, line=ln, client_key=key, location_id=e.location_id, quantity=q, move=move, received_by=actor)
        for ln in {id(x): x for x in (lines[e.line_no] for e in entries)}.values():
            ln.save(update_fields=["received"])
        if all(x.received == x.quantity for x in lines.values()):
            bt.status, bt.received_at = "received", timezone.now()
            bt.save(update_fields=["status", "received_at"])
        audit.record(action="inventory.branch_transfer.received", actor=actor, obj=bt, extra={"status": bt.status, "lines": len(entries), "move": move.reference})
    return bt, True


def close_short(*, actor, transfer: BranchTransfer, reason: str) -> BranchTransfer:
    """Accept that the rest of a transfer will not arrive. The missing stock stays in the transit location until it is written off with a stock adjustment."""
    rbac.require_perm(actor, B_RECEIVE, transfer.company_id, transfer.to_branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required.", code="reason_required")
    with transaction.atomic():
        bt = BranchTransfer.objects.unscoped().select_for_update().get(pk=transfer.pk)
        if bt.status != "in_transit":
            raise Conflict("This transfer has already been received.", code="already_received")
        bt.status, bt.received_at, bt.closing_note = "received", timezone.now(), f"Closed short: {reason}"
        bt.save(update_fields=["status", "received_at", "closing_note"])
        audit.record(action="inventory.branch_transfer.closed_short", actor=actor, obj=bt, extra={"reason": reason})
    return bt
