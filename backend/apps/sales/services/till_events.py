"""Things a till reports that never touch stock or the ledger: held sales, lines taken off before payment, receipt reprints.
Each is idempotent on an id the till made, so an offline till can replay it after a restart."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Count, Sum

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.services import audit, rbac
from apps.inventory.pricing.lookup import resolve_price
from apps.sales.models import HeldSale, LineVoid, ReceiptReprint, Sale, SaleVoid, Terminal

SELL = "sales.sale.create"


def _id(value, label: str) -> str:
    v = (value or "").strip()
    if not v or len(v) > 64:
        raise ValidationFailure(f"{label} is required (at most 64 characters).", code="id_required")
    return v


def _aware(value: datetime | None) -> datetime:
    if value is None or value.tzinfo is None:
        raise ValidationFailure("The time must include a time zone.", code="bad_time")
    return value


def _dec(value, label: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None
    if not d.is_finite() or d < 0 or d != d.quantize(Decimal("0.0001")):
        raise ValidationFailure(f"{label} must be zero or more, with at most 4 decimals.", code="bad_number")
    return d


# --- holds ------------------------------------------------------------------------------------------------
def hold_sale(*, actor, terminal: Terminal, client_hold_id: str, held_at: datetime, lines: list[dict], customer_id: int | None = None,
              note: str = "") -> tuple[HeldSale, bool]:
    """Park a cart. A held sale reserves no stock and posts nothing. Returns ``(hold, created)``."""
    hid = _id(client_hold_id, "client_hold_id")
    _aware(held_at)
    rbac.require_perm(actor, SELL, terminal.company_id, terminal.branch_id)
    if not lines:
        raise ValidationFailure("There is nothing to hold.", code="no_lines")
    clean = []
    for i, ln in enumerate(lines, 1):
        q = _dec(ln.get("quantity"), f"Line {i}: quantity")
        if q <= 0 or not ln.get("variant"):
            raise ValidationFailure(f"Line {i}: choose an item and a quantity above zero.", code="bad_line")
        price = None if ln.get("unit_price") in (None, "") else _dec(ln["unit_price"], f"Line {i}: price")
        clean.append({"variant": int(ln["variant"]), "quantity": f"{q:.4f}", "unit_price": None if price is None else f"{price:.4f}",
                      "packaging": ln.get("packaging"), "factor": None if ln.get("factor") in (None, "") else f"{_dec(ln['factor'], f'Line {i}: pack size'):.4f}",
                      "tax_rate": f"{_dec(ln.get('tax_rate', 0), f'Line {i}: tax rate'):.4f}", "discount_percent": f"{_dec(ln.get('discount_percent', 0), f'Line {i}: discount'):.4f}"})
    note = (note or "").strip()[:255]
    ex = HeldSale.objects.unscoped().filter(terminal=terminal, client_hold_id=hid).first()
    if ex is not None:
        if (ex.lines, ex.customer_id, ex.held_at) != (clean, customer_id, held_at):
            raise Conflict("This hold id was already used for a different cart.", code="idempotency_mismatch")
        return ex, False
    try:
        with transaction.atomic():
            h = HeldSale.objects.unscoped().create(company_id=terminal.company_id, branch_id=terminal.branch_id, terminal=terminal, cashier=actor,
                                                   client_hold_id=hid, held_at=held_at, customer_id=customer_id, note=note, lines=clean)
    except IntegrityError:
        return HeldSale.objects.unscoped().get(terminal=terminal, client_hold_id=hid), False
    audit.record(action="sales.hold.created", actor=actor, obj=h, after={"terminal": terminal.code, "lines": len(clean)})
    return h, True


def recall_hold(*, actor, terminal: Terminal, client_hold_id: str, at: datetime, reprice: bool = False) -> dict:
    """Take a held cart back. Prices are re-checked only if ``reprice`` (the cashier accepted); otherwise the held prices are kept
    and every line whose current price differs is listed as a warning. Safe to repeat."""
    hid = _id(client_hold_id, "client_hold_id")
    _aware(at)
    rbac.require_perm(actor, SELL, terminal.company_id, terminal.branch_id)
    with transaction.atomic():
        h = HeldSale.objects.unscoped().select_for_update().filter(terminal=terminal, client_hold_id=hid).first()
        if h is None:
            raise ValidationFailure("There is no such held sale on this till.", code="hold_not_found")
        if h.status == "discarded":
            raise Conflict("This held sale was discarded.", code="hold_discarded")
        if h.status == "held":
            h.status, h.closed_at, h.closed_by = "recalled", at, actor
            h.save(update_fields=["status", "closed_at", "closed_by", "updated_at"])
            audit.record(action="sales.hold.recalled", actor=actor, obj=h, after={"reprice": bool(reprice)})
    lines, warnings = [], []
    on_date = at.date()
    for i, ln in enumerate(h.lines, 1):
        row = dict(ln)
        try:
            now = resolve_price(h.company_id, ln["variant"], branch_id=h.branch_id, quantity=Decimal(ln["quantity"]), on_date=on_date, packaging_id=ln.get("packaging"))
            current = str(now.unit_price)
        except ValidationFailure as e:
            current = None
            if e.code != "no_price":
                raise
        if current != ln["unit_price"]:
            if reprice and current is not None:
                row["unit_price"] = current
            else:
                warnings.append({"line": i, "variant": ln["variant"], "held_price": ln["unit_price"], "current_price": current,
                                 "code": "no_price" if current is None else "price_changed"})
        lines.append(row)
    return {"client_hold_id": hid, "hold_status": h.status, "customer_id": h.customer_id, "note": h.note, "repriced": bool(reprice), "lines": lines, "price_warnings": warnings}


def discard_hold(*, actor, terminal: Terminal, client_hold_id: str, at: datetime) -> tuple[HeldSale, bool]:
    hid = _id(client_hold_id, "client_hold_id")
    _aware(at)
    rbac.require_perm(actor, SELL, terminal.company_id, terminal.branch_id)
    with transaction.atomic():
        h = HeldSale.objects.unscoped().select_for_update().filter(terminal=terminal, client_hold_id=hid).first()
        if h is None:
            raise ValidationFailure("There is no such held sale on this till.", code="hold_not_found")
        if h.status == "discarded":
            return h, False
        if h.status == "recalled":
            raise Conflict("This held sale was already recalled.", code="hold_recalled")
        h.status, h.closed_at, h.closed_by = "discarded", at, actor
        h.save(update_fields=["status", "closed_at", "closed_by", "updated_at"])
    audit.record(action="sales.hold.discarded", actor=actor, obj=h)
    return h, True


# --- a line taken off before payment -----------------------------------------------------------------------
def void_line(*, actor, terminal: Terminal, client_event_id: str, variant_id: int, quantity, unit_price, reason: str, voided_at: datetime) -> tuple[LineVoid, bool]:
    """A line removed from the cart before payment needs a reason. After payment only a return or a void of the sale is allowed."""
    eid = _id(client_event_id, "client_event_id")
    _aware(voided_at)
    rbac.require_perm(actor, SELL, terminal.company_id, terminal.branch_id)
    reason = (reason or "").strip()[:255]
    if not reason:
        raise ValidationFailure("Say why the line was removed.", code="reason_required")
    q = _dec(quantity, "Quantity")
    price = None if unit_price in (None, "") else _dec(unit_price, "Price")
    ex = LineVoid.objects.unscoped().filter(terminal=terminal, client_event_id=eid).first()
    if ex is not None:
        if (ex.variant_id, ex.quantity, ex.unit_price, ex.reason) != (variant_id, q, price, reason):
            raise Conflict("This event id was already used for a different line void.", code="idempotency_mismatch")
        return ex, False
    try:
        with transaction.atomic():
            v = LineVoid.objects.unscoped().create(company_id=terminal.company_id, branch_id=terminal.branch_id, terminal=terminal, cashier=actor,
                                                   client_event_id=eid, variant_id=variant_id, quantity=q, unit_price=price, reason=reason, voided_at=voided_at)
    except IntegrityError:
        return LineVoid.objects.unscoped().get(terminal=terminal, client_event_id=eid), False
    audit.record(action="sales.line.voided", actor=actor, obj=v, after={"variant": variant_id, "quantity": str(q), "reason": reason})
    return v, True


# --- reprint -----------------------------------------------------------------------------------------------
def log_reprint(*, actor, terminal: Terminal, client_event_id: str, receipt_no: str, printed_at: datetime) -> tuple[ReceiptReprint, bool]:
    """Every reprint is a logged copy, numbered per sale (copy 1, 2, ...). The first print is the original and is not logged here."""
    eid = _id(client_event_id, "client_event_id")
    _aware(printed_at)
    rbac.require_perm(actor, SELL, terminal.company_id, terminal.branch_id)
    sale = Sale.objects.unscoped().filter(company_id=terminal.company_id, receipt_no=(receipt_no or "").strip()).first()
    if sale is None or sale.branch_id != terminal.branch_id:
        raise ValidationFailure("There is no such receipt at this branch.", code="receipt_not_found")
    with transaction.atomic():
        Sale.objects.unscoped().select_for_update().get(pk=sale.pk)  # numbers the copies one at a time
        ex = ReceiptReprint.objects.unscoped().filter(terminal=terminal, client_event_id=eid).first()
        if ex is not None:
            if ex.sale_id != sale.pk:
                raise Conflict("This event id was already used for a different receipt.", code="idempotency_mismatch")
            return ex, False
        n = ReceiptReprint.objects.unscoped().filter(sale=sale).count() + 1
        r = ReceiptReprint.objects.unscoped().create(company_id=terminal.company_id, branch_id=terminal.branch_id, terminal=terminal, sale=sale,
                                                     client_event_id=eid, by=actor, printed_at=printed_at, copy_no=n)
    audit.record(action="sales.receipt.reprinted", actor=actor, obj=r, after={"receipt_no": sale.receipt_no, "copy_no": n})
    return r, True


# --- the report: who voids what ---------------------------------------------------------------------------
def void_report(*, company_id: int, start, end, branch_id: int | None = None) -> list[dict]:
    """Per cashier, between two dates: lines removed before payment (count and value) and whole sales voided."""
    lv = LineVoid.objects.unscoped().filter(company_id=company_id, voided_at__date__gte=start, voided_at__date__lte=end)
    sv = SaleVoid.objects.unscoped().filter(company_id=company_id, voided_at__date__gte=start, voided_at__date__lte=end)
    if branch_id:
        lv, sv = lv.filter(branch_id=branch_id), sv.filter(branch_id=branch_id)
    rows: dict[int, dict] = {}

    def row(uid):
        return rows.setdefault(uid, {"cashier": uid, "line_voids": 0, "line_void_value": Decimal(0), "sale_voids": 0, "sale_void_value": Decimal(0)})
    for v in lv.values("cashier_id", "quantity", "unit_price"):
        r = row(v["cashier_id"])
        r["line_voids"] += 1
        r["line_void_value"] += v["quantity"] * (v["unit_price"] or Decimal(0))
    for v in sv.values("cashier_id").annotate(n=Count("id"), t=Sum("total")):
        r = row(v["cashier_id"])
        r["sale_voids"], r["sale_void_value"] = v["n"], v["t"] or Decimal(0)
    from apps.core.models import User
    names = dict(User.objects.filter(pk__in=rows).values_list("pk", "full_name"))
    return [{**r, "cashier_name": names.get(uid, ""), "line_void_value": f"{r['line_void_value']:.4f}", "sale_void_value": f"{r['sale_void_value']:.4f}"} for uid, r in sorted(rows.items())]
