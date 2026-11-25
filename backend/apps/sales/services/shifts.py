"""Open and close till shifts.

Both calls are idempotent on ``(terminal, client_shift_id)`` so an offline till can replay them. Expected cash is the
opening float plus the cash tendered on that terminal's sales, less cash refunds paid out, between open and close. It is frozen at close, so a sale that
reaches the server later (a till that synced late) is not in it; the staff report also shows the figure recomputed now.
A variance is recorded, not posted to the ledger (see KNOWN-GAPS)."""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.services import audit, rbac
from apps.sales.models import SalePayment, SaleReturn, SaleVoid, Shift, Terminal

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


def close_shift(*, actor, terminal: Terminal, client_shift_id: str, closed_at: datetime, counted_cash, note: str = "") -> tuple[Shift, bool]:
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
        expected = shift.opening_float + cash_taken(terminal.pk, shift.opened_at, closed_at)
        shift.closed_at, shift.closed_by, shift.counted_cash = closed_at, actor, counted
        shift.expected_cash, shift.variance, shift.close_note = expected, counted - expected, note
        shift.save()
    audit.record(action="sales.shift.closed", actor=actor, obj=shift,
                 after={"counted": str(counted), "expected": str(expected), "variance": str(counted - expected)})
    return shift, True
