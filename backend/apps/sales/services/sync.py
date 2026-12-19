"""Upload of a till's offline sale queue. Each sale stands alone: one refusal never blocks the others, and a replay of a
sale already recorded is reported as a duplicate. The device supplies the cashier; the cashier must exist and hold
``sales.sale.create`` at the till's branch, exactly as for a live sale."""

from __future__ import annotations

from apps.core.exceptions import DomainError
from apps.core.models import User
from apps.core.services import audit
from apps.sales.services import cashiers, rejections
from apps.sales.services import sales as sale_svc
from apps.sales.services import shifts as shift_svc
from apps.sales.services import till_events as ev_svc
from apps.sales.services.devices import DeviceCredential

MAX_BATCH = 100


def _refuse(terminal, it: dict, code: str, detail: str) -> dict:
    rejections.record_rejection(terminal, it, code, detail)
    return {"client_txn_id": it["client_txn_id"], "status": "rejected", "code": code, "detail": detail}


def upload_sales(cred: DeviceCredential, items: list[dict]) -> list[dict]:
    terminal = cred.device.terminal
    results = []
    for it in items:
        txn = it["client_txn_id"]
        if (note := rejections.dismissed_note(terminal, txn)) is not None:
            # the office decided this sale is not to be recorded; telling the till lets it stop showing it as needing attention
            results.append({"client_txn_id": txn, "status": "dismissed", "detail": note})
            continue
        cashier = User.objects.filter(pk=it["cashier"], is_active=True).first()
        if cashier is None:
            results.append(_refuse(terminal, it, "unknown_cashier", "The cashier is not an active user."))
            continue
        if not cashiers.is_enrolled(terminal.company_id, cashier.pk):
            results.append(_refuse(terminal, it, "cashier_not_enrolled", "This cashier has no till PIN, so cannot be named on a till sale."))
            continue
        try:
            sale, created = sale_svc.record_sale(
                actor=cashier, terminal=terminal, client_txn_id=txn, sold_at=it["sold_at"],
                lines=[sale_svc.SaleLineIn(x["variant"], x["quantity"], x["unit_price"], x["tax_rate"], x["discount_percent"],
                                          x.get("packaging"), x.get("factor")) for x in it["lines"]],
                payments=[sale_svc.PaymentIn(x["method"], x["amount"], x["reference"]) for x in it["payments"]],
                customer_id=it.get("customer"), redeem_points=it.get("redeem_points", 0))
        except DomainError as e:
            results.append(_refuse(terminal, it, e.code, e.message))
            continue
        rejections.mark_accepted(terminal, txn, sale.receipt_no)
        if created:
            audit.record(action="sales.sale.synced_from_device", actor=cashier, obj=sale,
                         after={"device_id": cred.device.pk, "device": cred.device.name, "client_txn_id": txn})
        results.append({"client_txn_id": txn, "status": "created" if created else "duplicate", "sale_id": sale.pk,
                        "receipt_no": sale.receipt_no})
    return results


def upload_shifts(cred: DeviceCredential, items: list[dict]) -> list[dict]:
    """Shift opens and closes, processed in the order sent (an open must precede its close)."""
    terminal = cred.device.terminal
    results = []
    for it in items:
        cid = it["client_shift_id"]
        base = {"client_shift_id": cid, "event": it["event"]}
        cashier = User.objects.filter(pk=it["cashier"], is_active=True).first()
        if cashier is None or not cashiers.is_enrolled(terminal.company_id, cashier.pk):
            results.append({**base, "status": "rejected", "code": "cashier_not_enrolled",
                            "detail": "The cashier is not enrolled with a till PIN."})
            continue
        try:
            if it["event"] == "open":
                shift, created = shift_svc.open_shift(actor=cashier, terminal=terminal, client_shift_id=cid,
                                                      opened_at=it["at"], opening_float=it["opening_float"])
            elif it["event"] in {"cash_in", "cash_out"}:
                move, created = shift_svc.record_cash_movement(actor=cashier, terminal=terminal, client_shift_id=cid, client_move_id=it["client_move_id"],
                                                               kind=it["event"][5:], amount=it["amount"], reason=it.get("reason", ""), moved_at=it["at"])
                results.append({**base, "client_move_id": it["client_move_id"], "status": "created" if created else "duplicate", "move_id": move.pk})
                continue
            else:
                approver = User.objects.filter(pk=it["approver"], is_active=True).first() if it.get("approver") else None
                shift, created = shift_svc.close_shift(actor=cashier, terminal=terminal, client_shift_id=cid, closed_at=it["at"],
                                                       counted_cash=it["counted_cash"], note=it.get("note", ""), approved_by=approver)
        except DomainError as e:
            results.append({**base, "status": "rejected", "code": e.code, "detail": e.message})
            continue
        row = {**base, "status": "created" if created else "duplicate", "shift_id": shift.pk}
        if it["event"] == "close":
            row.update(expected_cash=str(shift.expected_cash), variance=str(shift.variance))
        results.append(row)
    return results


def upload_till_events(cred: DeviceCredential, items: list[dict]) -> list[dict]:
    """Holds, recalls, line voids and reprints, in the order sent. Each stands alone and is safe to replay."""
    terminal = cred.device.terminal
    results = []
    for it in items:
        eid = it["client_event_id"]
        base = {"client_event_id": eid, "event": it["event"]}
        cashier = User.objects.filter(pk=it["cashier"], is_active=True).first()
        if cashier is None or not cashiers.is_enrolled(terminal.company_id, cashier.pk):
            results.append({**base, "status": "rejected", "code": "cashier_not_enrolled", "detail": "The cashier is not enrolled with a till PIN."})
            continue
        try:
            ev = it["event"]
            if ev == "hold":
                _, created = ev_svc.hold_sale(actor=cashier, terminal=terminal, client_hold_id=eid, held_at=it["at"], lines=it["lines"],
                                              customer_id=it.get("customer"), note=it.get("note", ""))
                results.append({**base, "status": "created" if created else "duplicate"})
            elif ev == "recall":
                results.append({**base, "status": "ok", **ev_svc.recall_hold(actor=cashier, terminal=terminal, client_hold_id=eid, at=it["at"], reprice=it.get("reprice", False))})
            elif ev == "discard":
                _, created = ev_svc.discard_hold(actor=cashier, terminal=terminal, client_hold_id=eid, at=it["at"])
                results.append({**base, "status": "created" if created else "duplicate"})
            elif ev == "line_void":
                _, created = ev_svc.void_line(actor=cashier, terminal=terminal, client_event_id=eid, variant_id=it["variant"], quantity=it["quantity"],
                                              unit_price=it.get("unit_price"), reason=it.get("reason", ""), voided_at=it["at"])
                results.append({**base, "status": "created" if created else "duplicate"})
            else:
                r, created = ev_svc.log_reprint(actor=cashier, terminal=terminal, client_event_id=eid, receipt_no=it["receipt_no"], printed_at=it["at"])
                results.append({**base, "status": "created" if created else "duplicate", "copy_no": r.copy_no})
        except DomainError as e:
            results.append({**base, "status": "rejected", "code": e.code, "detail": e.message})
    return results
