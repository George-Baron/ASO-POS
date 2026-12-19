"""Open and close till shifts.

Both calls are idempotent on ``(terminal, client_shift_id)`` so an offline till can replay them. Expected cash is the
opening float plus the cash tendered on that terminal's sales, less cash refunds paid out, between open and close. It is frozen at close, so a sale that
reaches the server later (a till that synced late) is not in it; the staff report also shows the figure recomputed now.
A difference is posted to the company's cash over/short account when the shift closes, in the same transaction, so a closed period or a missing account
keeps the shift open instead of hiding the difference. Above the company's limit a second person must approve the close."""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounting.services.posting import JLine, post_entry
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.services import audit, rbac
from apps.sales.models import (
    CashMovement,
    PostingAccounts,
    SalePayment,
    SaleReturn,
    SalesSettings,
    SaleVoid,
    Shift,
    Terminal,
)

FOUR = Decimal("0.0001")
ZERO = Decimal(0)


def _money(value, label: str, code: str, *, allow_negative=False) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code=code)
    if d < 0 and not allow_negative:
        raise ValidationFailure(f"{label} cannot be negative.", code=code)
    return d


def _check_id(client_shift_id: str) -> str:
    v = (client_shift_id or "").strip()
    if not v or len(v) > 64:
        raise ValidationFailure("client_shift_id is required (at most 64 characters).", code="shift_id_required")
    return v


def _aware(value: datetime | None, label: str) -> datetime:
    if value is None or value.tzinfo is None:
        raise ValidationFailure(f"{label} must include a time zone.", code="bad_time")
    return value


def cash_taken(terminal_id: int, start: datetime, end: datetime) -> Decimal:
    total = SalePayment.objects.unscoped().filter(
        sale__terminal_id=terminal_id, method="cash", sale__sold_at__gte=start, sale__sold_at__lte=end).aggregate(t=Sum("amount"))["t"]
    refunded = SaleReturn.objects.unscoped().filter(
        sale__terminal_id=terminal_id, refund_method="cash", status="completed", completed_at__gte=start, completed_at__lte=end).aggregate(t=Sum("total_value"))["t"]
    voided = SaleVoid.objects.unscoped().filter(
        sale__terminal_id=terminal_id, voided_at__gte=start, voided_at__lte=end).aggregate(t=Sum("cash_amount"))["t"]
    return (total or ZERO) - (refunded or ZERO) - (voided or ZERO)


def movement_total(shift_id: int) -> Decimal:
    """Cash put in less cash taken out during one shift."""
    rows = CashMovement.objects.unscoped().filter(shift_id=shift_id).values("kind").annotate(t=Sum("amount"))
    by = {r["kind"]: r["t"] for r in rows}
    return (by.get("in") or ZERO) - (by.get("out") or ZERO)


def record_cash_movement(*, actor, terminal: Terminal, client_shift_id: str, client_move_id: str, kind: str, amount, reason: str,
                         moved_at: datetime) -> tuple[CashMovement, bool]:
    """Cash in or out of the drawer, with a reason. Returns ``(movement, created)``; a replay returns the original."""
    cid, mid = _check_id(client_shift_id), (client_move_id or "").strip()
    if not mid or len(mid) > 64:
        raise ValidationFailure("client_move_id is required (at most 64 characters).", code="move_id_required")
    _aware(moved_at, "moved_at")
    rbac.require_perm(actor, "sales.sale.create", terminal.company_id, terminal.branch_id)
    if kind not in {"in", "out"}:
        raise ValidationFailure("Choose cash in or cash out.", code="bad_kind")
    amt = _money(amount, "Amount", "bad_amount")
    if amt <= 0:
        raise ValidationFailure("Amount must be more than zero.", code="bad_amount")
    reason = (reason or "").strip()[:255]
    if not reason:
        raise ValidationFailure("Say why the cash moved.", code="reason_required")
    with transaction.atomic():
        shift = Shift.objects.unscoped().select_for_update().filter(terminal=terminal, client_shift_id=cid).first()
        if shift is None:
            raise ValidationFailure("There is no such shift on this till.", code="shift_not_found")
        ex = CashMovement.objects.unscoped().filter(shift=shift, client_move_id=mid).first()
        if ex is not None:
            if (ex.kind, ex.amount, ex.reason, ex.moved_at) != (kind, amt, reason, moved_at):
                raise Conflict("This cash movement id was already used for a different movement.", code="idempotency_mismatch")
            return ex, False
        if shift.closed_at is not None:
            raise Conflict("This shift is closed.", code="shift_closed")
        m = CashMovement.objects.unscoped().create(company_id=terminal.company_id, branch_id=terminal.branch_id, shift=shift, client_move_id=mid,
                                                   kind=kind, amount=amt, reason=reason, moved_at=moved_at, by=actor)
    audit.record(action="sales.shift.cash_moved", actor=actor, obj=m, after={"kind": kind, "amount": str(amt), "reason": reason})
    return m, True


def _post_variance(actor, terminal: Terminal, shift: Shift, variance: Decimal, closed_at: datetime) -> int:
    accts = PostingAccounts.objects.unscoped().filter(company_id=terminal.company_id).first()
    if accts is None or accts.cash_over_short_id is None:
        raise Conflict("Set the cash over/short account before closing a shift that does not balance.", code="over_short_account_missing")
    short, memo = abs(variance), f"Drawer difference, till {terminal.code}"
    lines = ([JLine(accts.cash_over_short_id, debit=short, description=memo), JLine(accts.cash_id, credit=short, description=memo)] if variance < 0
             else [JLine(accts.cash_id, debit=short, description=memo), JLine(accts.cash_over_short_id, credit=short, description=memo)])
    entry = post_entry(actor=actor, company=terminal.company, branch=terminal.branch, entry_date=timezone.localdate(closed_at),
                       source_type="shift_variance", source_id=str(shift.pk), lines=lines, memo=memo)
    return entry.pk


def _second_person(actor, terminal: Terminal, variance: Decimal, approved_by):
    row = SalesSettings.objects.unscoped().filter(company_id=terminal.company_id).first()
    limit = row.shift_variance_limit if row else None
    if limit is None or abs(variance) <= limit:
        return None
    msg = f"The difference of {abs(variance):f} is above the limit of {limit:f}. A second person must approve closing this shift."
    if approved_by is None or approved_by.pk == actor.pk:
        raise PermissionFailure(msg, code="second_person_required")
    if not rbac.has_perm(approved_by, "sales.shift.approve", terminal.company_id, terminal.branch_id):
        raise PermissionFailure(msg, code="second_person_required")
    return approved_by


def open_shift(*, actor, terminal: Terminal, client_shift_id: str, opened_at: datetime, opening_float) -> tuple[Shift, bool]:
    """Returns ``(shift, created)``. A replay of the same open returns the original."""
    cid = _check_id(client_shift_id)
    _aware(opened_at, "opened_at")
    rbac.require_perm(actor, "sales.sale.create", terminal.company_id, terminal.branch_id)
    amount = _money(opening_float, "Opening float", "bad_float")
    ex = Shift.objects.unscoped().filter(terminal=terminal, client_shift_id=cid).first()
    if ex is not None:
        if ex.cashier_id != actor.pk or ex.opened_at != opened_at or ex.opening_float != amount:
            raise Conflict("This shift id was already used for a different shift.", code="idempotency_mismatch")
        return ex, False
    if not terminal.is_active:
        raise Conflict("This terminal is switched off.", code="terminal_inactive")
    try:
        with transaction.atomic():
            shift = Shift.objects.unscoped().create(company_id=terminal.company_id, branch_id=terminal.branch_id, terminal=terminal,
                                                   cashier=actor, client_shift_id=cid, opened_at=opened_at, opening_float=amount)
    except IntegrityError as e:
        if "one_open_shift_per_terminal" in str(e):
            raise Conflict("This till already has an open shift. Close it first.", code="shift_already_open") from None
        raise
    audit.record(action="sales.shift.opened", actor=actor, obj=shift, after={"terminal": terminal.code, "opening_float": str(amount)})
    return shift, True


def close_shift(*, actor, terminal: Terminal, client_shift_id: str, closed_at: datetime, counted_cash, note: str = "", approved_by=None) -> tuple[Shift, bool]:
    cid = _check_id(client_shift_id)
    _aware(closed_at, "closed_at")
    rbac.require_perm(actor, "sales.sale.create", terminal.company_id, terminal.branch_id)
    counted = _money(counted_cash, "Counted cash", "bad_count")
    note = (note or "").strip()[:500]
    with transaction.atomic():
        shift = Shift.objects.unscoped().select_for_update().filter(terminal=terminal, client_shift_id=cid).first()
        if shift is None:
            raise ValidationFailure("There is no such shift on this till.", code="shift_not_found")
        if shift.closed_at is not None:
            if shift.counted_cash != counted or shift.closed_at != closed_at:
                raise Conflict("This shift is already closed with a different count.", code="already_closed")
            return shift, False
        if closed_at < shift.opened_at:
            raise ValidationFailure("A shift cannot close before it opened.", code="bad_time")
        expected = shift.opening_float + cash_taken(terminal.pk, shift.opened_at, closed_at) + movement_total(shift.pk)
        variance = counted - expected
        if variance != 0:
            second = _second_person(actor, terminal, variance, approved_by)
            shift.variance_entry_id = _post_variance(actor, terminal, shift, variance, closed_at)  # a refusal here rolls the close back
            shift.approved_by = second
        shift.closed_at, shift.closed_by, shift.counted_cash = closed_at, actor, counted
        shift.expected_cash, shift.variance, shift.close_note = expected, variance, note
        shift.save()
    audit.record(action="sales.shift.closed", actor=actor, obj=shift,
                 after={"counted": str(counted), "expected": str(expected), "variance": str(counted - expected),
                        "approved_by": shift.approved_by_id, "journal_entry": shift.variance_entry_id})
    return shift, True
