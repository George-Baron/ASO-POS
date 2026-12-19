"""Returns to supplier: stock goes back against the ORIGINAL receipt, capped at what was received and not already returned.

One transaction: stock issue (at the cost the stock carries) + journal (Dr goods received not invoiced, Cr inventory).
The supplier's credit note is expected; the return is marked ``credit_expected``. A receipt line that is already on a
supplier bill is refused (``receipt_billed``): the credit note route for billed goods is not built yet.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.accounting.services.posting import JLine, post_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company, StockLocation
from apps.core.services import audit, numbering, rbac
from apps.inventory.models import StockMoveLine
from apps.inventory.services import holds, ledger
from apps.purchasing.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrderLine,
    PurchasingAccounts,
    SupplierReturn,
    SupplierReturnLine,
)
from apps.purchasing.services.bills import billed_quantity

CREATE = "purchasing.return.create"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)


@dataclass(frozen=True)
class ReturnLineIn:
    line_no: int  # the receipt's line number
    quantity: Decimal | str  # BASE units


def returned_quantity(receipt_line_id: int) -> Decimal:
    return SupplierReturnLine.objects.unscoped().filter(receipt_line_id=receipt_line_id).aggregate(t=Sum("quantity"))["t"] or ZERO


def _qty(v) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("Quantity must be a number.", code="bad_quantity") from None
    if not d.is_finite() or d <= 0 or d != d.quantize(FOUR):
        raise ValidationFailure("Quantity must be more than zero, with at most 4 decimals.", code="bad_quantity")
    return d


def return_to_supplier(*, actor, company: Company, receipt: GoodsReceipt, client_key: str, reason: str, lines: list[ReturnLineIn],
                       from_location: StockLocation | None = None, returned_at: datetime | None = None,
                       release_hold_ref: str | None = None, second_person=None) -> SupplierReturn:
    rbac.require_perm(actor, CREATE, company.pk, receipt.branch_id)
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("A client key of 1 to 64 characters is required.", code="client_key_required")
    if receipt.company_id != company.pk:
        raise ValidationFailure("That receipt belongs to a different company.", code="company_mismatch")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("Say why the goods are going back.", code="reason_required")
    if not lines:
        raise ValidationFailure("Nothing to return.", code="no_lines")
    want: dict[int, Decimal] = {}
    for ln in lines:
        want[ln.line_no] = want.get(ln.line_no, ZERO) + _qty(ln.quantity)
    loc = from_location or receipt.location
    if loc.branch_id != receipt.branch_id:
        raise ValidationFailure("The stock must leave from a location in the receiving branch.", code="location_branch_mismatch")
    returned_at = returned_at or timezone.now()
    h = hashlib.sha256(json.dumps([receipt.pk, loc.pk, reason, sorted((k, f"{v:f}") for k, v in want.items())]).encode()).hexdigest()
    ex = SupplierReturn.objects.unscoped().filter(company=company, client_key=key).first()
    if ex is not None:
        if ex.request_hash != h:
            raise Conflict("This return was already posted with different content.", code="idempotency_mismatch")
        return ex
    accts = PurchasingAccounts.objects.unscoped().filter(company=company).first()
    if accts is None:
        raise Conflict("Set the purchasing accounts before returning goods.", code="purchasing_accounts_missing")
    try:
        with transaction.atomic():
            rlines = {x.line_no: x for x in GoodsReceiptLine.objects.unscoped().select_for_update().filter(receipt=receipt)}
            for no, q in want.items():
                rl = rlines.get(no)
                if rl is None:
                    raise ValidationFailure(f"The receipt has no line {no}.", code="unknown_line")
                if billed_quantity(rl.pk) > 0:
                    raise Conflict(f"Line {no} is already on a supplier bill. Returning billed goods needs a credit note, which is not built yet.", code="receipt_billed")
                room = rl.quantity - returned_quantity(rl.pk)
                if q > room:
                    raise Conflict(f"Only {room:f} of line {no} can still go back (received {rl.quantity:f}, already returned {rl.quantity - room:f}).",
                                   code="return_exceeds_receipt", extra={"line": no, "room": f"{room:f}"})
            if release_hold_ref:
                need = sum(want.values(), ZERO)
                holds.release_hold(actor=actor, company=company, hold_ref=release_hold_ref, quantity=min(need, holds.open_quantity(release_hold_ref, company.pk)),
                                   reason=f"Returned to supplier: {reason}", second_person=second_person)
            reference = numbering.allocate(company=company, doc_type="supplier_return", branch=receipt.branch)
            move = ledger.post_move(
                actor=actor, company=company, branch=receipt.branch, move_type="issue", source_type="supplier_return", source_id=key, posted_at=returned_at, memo=reference,
                lines=[ledger.Line(variant_id=rlines[no].variant_id, quantity=q, from_location_id=loc.pk, batch_id=rlines[no].batch_id) for no, q in sorted(want.items())])
            costs = {ml.line_no: ml.cost_amount for ml in StockMoveLine.objects.unscoped().filter(move=move)}
            total = sum((costs[i] for i in range(1, len(want) + 1)), ZERO)
            sr = SupplierReturn.objects.unscoped().create(
                company=company, branch=receipt.branch, reference=reference, receipt=receipt, supplier=receipt.supplier, client_key=key, request_hash=h,
                reason=reason[:500], returned_at=returned_at, total_value=total, returned_by=actor)
            SupplierReturnLine.objects.unscoped().bulk_create([
                SupplierReturnLine(supplier_return=sr, receipt_line=rlines[no], quantity=q, cost_amount=costs[i]) for i, (no, q) in enumerate(sorted(want.items()), 1)])
            if total > 0:
                post_entry(actor=actor, company=company, branch=receipt.branch, entry_date=returned_at.date(), source_type="supplier_return", source_id=str(sr.pk), memo=sr.reference,
                           lines=[JLine(accts.grni_id, debit=total, description=sr.reference), JLine(accts.inventory_id, credit=total, description=sr.reference)])
            # the order is open for those units again
            if receipt.purchase_order_id:
                for no, q in want.items():
                    PurchaseOrderLine.objects.unscoped().filter(order_id=receipt.purchase_order_id, variant_id=rlines[no].variant_id).update(received_quantity=F("received_quantity") - q)
    except IntegrityError:
        ex = SupplierReturn.objects.unscoped().filter(company=company, client_key=key).first()
        if ex is not None:
            return ex
        raise
    audit.record(action="purchasing.return.posted", actor=actor, obj=sr, extra={"receipt": receipt.reference, "total": str(total)})
    return sr
