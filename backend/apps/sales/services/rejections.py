"""The office's record of till sales the server refused (see ``RejectedSale``)."""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.services import audit, rbac
from apps.sales.models import RejectedSale, Terminal


def _payload(it: dict) -> tuple[dict, Decimal]:
    lines = [{k: (None if v is None else str(v)) for k, v in {"variant": x["variant"], "quantity": x["quantity"], "unit_price": x["unit_price"],
                                                                "tax_rate": x["tax_rate"], "discount_percent": x["discount_percent"]}.items()} for x in it["lines"]]
    pays = [{"method": x["method"], "amount": str(x["amount"]), "reference": x.get("reference", "")} for x in it["payments"]]
    return {"lines": lines, "payments": pays}, sum((Decimal(str(x["amount"])) for x in it["payments"]), Decimal(0))


def record_rejection(terminal: Terminal, it: dict, code: str, detail: str) -> RejectedSale:
    """Create the record, or add one more attempt to it. A dismissed record stays dismissed."""
    payload, paid = _payload(it)
    now = timezone.now()
    with transaction.atomic():
        row = RejectedSale.objects.unscoped().select_for_update().filter(terminal=terminal, client_txn_id=it["client_txn_id"]).first()
        if row is None:
            return RejectedSale.objects.unscoped().create(
                company_id=terminal.company_id, branch_id=terminal.branch_id, terminal=terminal, client_txn_id=it["client_txn_id"],
                cashier_id_sent=it["cashier"], sold_at=it["sold_at"], paid_total=paid, payload=payload, code=code[:60], detail=detail[:500],
                first_rejected_at=now, last_rejected_at=now)
        row.attempts += 1
        row.last_rejected_at, row.code, row.detail = now, code[:60], detail[:500]
        if row.status == RejectedSale.RESOLVED:
            row.status, row.resolved_at, row.resolved_by = RejectedSale.OPEN, None, None  # it was accepted, then refused again: look again
        row.save()
        return row


def mark_accepted(terminal: Terminal, client_txn_id: str, receipt_no: str) -> None:
    """The till's sale was recorded after all (the cause was fixed and the till retried)."""
    row = RejectedSale.objects.unscoped().filter(terminal=terminal, client_txn_id=client_txn_id).exclude(status=RejectedSale.RESOLVED).first()
    if row is None:
        return
    row.status, row.resolved_at, row.resolution_note = RejectedSale.RESOLVED, timezone.now(), f"Recorded later as receipt {receipt_no}."
    row.save(update_fields=["status", "resolved_at", "resolution_note", "updated_at"])


def dismissed_note(terminal: Terminal, client_txn_id: str) -> str | None:
    row = RejectedSale.objects.unscoped().filter(terminal=terminal, client_txn_id=client_txn_id, status=RejectedSale.DISMISSED).first()
    return None if row is None else row.resolution_note


def dismiss(*, actor, row: RejectedSale, reason: str) -> RejectedSale:
    """A manager closes a refused sale without recording it, for example because the goods never left or it was handled by hand."""
    rbac.require_perm(actor, "sales.rejected.resolve", row.company_id, row.branch_id)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("A reason is required to dismiss a refused sale.", code="reason_required")
    with transaction.atomic():
        row = RejectedSale.objects.unscoped().select_for_update().get(pk=row.pk)
        if row.status != RejectedSale.OPEN:
            raise Conflict(f"This one is already {row.status}.", code="not_open")
        row.status, row.resolved_at, row.resolved_by, row.resolution_note = RejectedSale.DISMISSED, timezone.now(), actor, reason[:500]
        row.save()
    audit.record(action="sales.rejected.dismissed", actor=actor, obj=row, after={"txn": row.client_txn_id, "paid": str(row.paid_total), "reason": reason[:500]})
    return row
