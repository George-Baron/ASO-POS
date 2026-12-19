"""Goods receipts: stock comes in at the supplier's cost and a goods-received-not-invoiced accrual is posted, in ONE
transaction, idempotent on a client key. A receipt is never edited: a mistake is undone by ``reverse_receipt``."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import F

from apps.accounting.models import JournalEntry
from apps.accounting.services.posting import JLine, post_entry, reverse_entry
from apps.catalog.models import Batch
from apps.catalog.selectors import catalogue as catalog_sel
from apps.catalog.selectors import packaging as pack_sel
from apps.catalog.services.catalogue import normalise_code
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import audit, numbering, rbac
from apps.inventory.models import StockMove
from apps.inventory.services import ledger
from apps.purchasing.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    GoodsReceiptReversal,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchasingAccounts,
    Supplier,
)
from apps.purchasing.services.orders import to_base_line

CREATE, DIRECT, REVERSE = "purchasing.receipt.create", "purchasing.receipt.direct", "purchasing.receipt.reverse"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)
MAX_LINES = 500
__all__ = ["GoodsReceiptReversal", "ReceiptLineIn", "receive_goods", "reverse_receipt"]


@dataclass(frozen=True)
class ReceiptLineIn:
    variant_id: int
    quantity: Decimal
    unit_cost: Decimal | None = None  # defaults to the order's cost; required for a direct receipt
    batch_number: str = ""
    expiry_on: date | None = None
    packaging_id: int | None = None  # set: quantity counts packs and unit_cost is per pack
    # filled in by _clean
    packaging_name: str = ""
    factor: Decimal = Decimal(1)
    pack_quantity: Decimal | None = None
    pack_unit_cost: Decimal | None = None


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code=code)
    return d


def _hash(company_id, branch_id, supplier_id, po_id, location_id, supplier_ref, received_at, lines) -> str:
    payload = [company_id, branch_id, supplier_id, po_id, location_id, supplier_ref, received_at.isoformat(),
               [[ln.variant_id, str(ln.quantity), None if ln.unit_cost is None else str(ln.unit_cost), ln.batch_number,
                 ln.expiry_on.isoformat() if ln.expiry_on else None] + ([ln.packaging_id] if ln.packaging_id is not None else [])
                for ln in lines]]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def _existing(company_id: int, key: str, h: str) -> GoodsReceipt | None:
    ex = GoodsReceipt.objects.unscoped().filter(company_id=company_id, client_key=key).first()
    if ex is None:
        return None
    if ex.request_hash != h:
        raise Conflict("This client key was already used for a different receipt.", code="idempotency_conflict")
    return ex


def _clean(lines: list[ReceiptLineIn], po: PurchaseOrder | None, company: Company) -> list[ReceiptLineIn]:
    if not lines:
        raise ValidationFailure("A receipt needs at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per receipt.", code="too_many_lines")
    rules = catalog_sel.stock_rules({ln.variant_id for ln in lines})
    ordered = {}
    if po is not None:
        ordered = {ln.variant_id: ln for ln in PurchaseOrderLine.objects.unscoped().filter(order=po)}
    out = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        q = _dec(ln.quantity, n + "quantity", "bad_quantity")
        if q <= 0:
            raise ValidationFailure(n + "quantity must be greater than zero.", code="bad_quantity")
        r = rules.get(ln.variant_id)
        if r is None or r.company_id != company.pk:
            raise ValidationFailure(n + "unknown product variant.", code="unknown_variant")
        if not r.is_goods:
            raise ValidationFailure(n + "services are not stocked.", code="not_goods")
        if po is not None and ln.variant_id not in ordered:
            raise ValidationFailure(n + "this product is not on the order.", code="not_on_order")
        cost = None if ln.unit_cost is None else _dec(ln.unit_cost, n + "unit cost", "bad_unit_cost")
        if cost is None:
            if po is None:
                raise ValidationFailure(n + "a unit cost is required when receiving without an order.", code="unit_cost_required")
            cost = ordered[ln.variant_id].unit_cost  # the order's cost per base unit
            if ln.packaging_id is not None:
                cost = (cost * pack_sel.get_pack(company.pk, ln.variant_id, ln.packaging_id, usage="purchase").factor).quantize(
                    FOUR, rounding=ROUND_HALF_UP)  # shown per pack
        if cost < 0:
            raise ValidationFailure(n + "unit cost cannot be negative.", code="bad_unit_cost")
        bn = (ln.batch_number or "").strip()
        if r.track_batches:
            if not normalise_code(bn):
                raise ValidationFailure(n + "this product is batch tracked: a batch number is required.", code="batch_required")
            if r.track_expiry and ln.expiry_on is None:
                raise ValidationFailure(n + "this product is expiry tracked: an expiry date is required.", code="expiry_required")
        elif bn or ln.expiry_on:
            raise ValidationFailure(n + "this product is not batch tracked.", code="not_batch_tracked")
        if ln.packaging_id is None:
            out.append(ReceiptLineIn(ln.variant_id, q, cost, bn, ln.expiry_on))
        else:
            base_q, base_c, pack = to_base_line(company.pk, ln.variant_id, ln.packaging_id, q, cost)
            out.append(ReceiptLineIn(ln.variant_id, base_q, base_c, bn, ln.expiry_on, ln.packaging_id, pack.name, pack.factor, q, cost))
    return out


def _batch_for(company: Company, variant_id: int, number: str, expiry_on: date | None) -> Batch:
    existing = Batch.objects.unscoped().filter(company=company, variant_id=variant_id, batch_number__iexact=number).first()
    if existing:
        return existing
    return Batch.objects.unscoped().create(company=company, variant_id=variant_id, batch_number=number, expiry_on=expiry_on)


def receive_goods(*, actor, company: Company, branch: Branch, supplier: Supplier, purchase_order: PurchaseOrder | None,
                  location: StockLocation, client_key: str, received_at: datetime, lines: list[ReceiptLineIn],
                  supplier_ref: str = "", memo: str = "") -> GoodsReceipt:
    rbac.require_perm(actor, CREATE, company.pk, branch.pk)
    if purchase_order is None:
        rbac.require_perm(actor, DIRECT, company.pk, branch.pk)
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("A client key of 1 to 64 characters is required.", code="client_key_required")
    if branch.company_id != company.pk or supplier.company_id != company.pk:
        raise ValidationFailure("Branch and supplier must belong to the company.", code="company_mismatch")
    if location.company_id != company.pk:
        raise ValidationFailure("Location belongs to a different company.", code="location_company_mismatch")
    if location.branch_id != branch.pk:
        raise ValidationFailure(f"Location {location.code} is not in this branch.", code="location_branch_mismatch")
    po = purchase_order
    if po is not None and (po.company_id != company.pk or po.branch_id != branch.pk or po.supplier_id != supplier.pk):
        raise ValidationFailure("The order does not match this company, branch and supplier.", code="order_mismatch")
    clean = _clean(lines, po, company)
    h = _hash(company.pk, branch.pk, supplier.pk, po.pk if po else None, location.pk, (supplier_ref or "").strip(), received_at, clean)
    if (ex := _existing(company.pk, key, h)) is not None:
        return ex
    if po is not None and po.status != "approved":
        raise Conflict(f"Only an approved, open order can be received against; this one is {po.status}.", code="po_not_open")
    accts = PurchasingAccounts.objects.unscoped().filter(company=company).first()
    if accts is None:
        raise Conflict("Set the purchasing accounts before receiving goods.", code="purchasing_accounts_missing")
    try:
        with transaction.atomic():
            return _post(actor, company, branch, supplier, po, location, key, h, (supplier_ref or "").strip(), (memo or "").strip()[:500],
                         received_at, clean, accts)
    except IntegrityError as e:
        if "uniq_receipt_client_key" in str(e) and (ex := _existing(company.pk, key, h)):
            return ex  # a concurrent identical request won the race
        raise


def _post(actor, company, branch, supplier, po, location, key, h, supplier_ref, memo, received_at, clean, accts) -> GoodsReceipt:
    plines = {}
    if po is not None:
        locked = PurchaseOrder.objects.unscoped().select_for_update().get(pk=po.pk)
        if locked.status != "approved":
            raise Conflict(f"Only an approved, open order can be received against; this one is {locked.status}.", code="po_not_open")
        plines = {ln.variant_id: ln for ln in PurchaseOrderLine.objects.unscoped().select_for_update().filter(order=po)}
        want = defaultdict(lambda: ZERO)
        for ln in clean:
            want[ln.variant_id] += ln.quantity
        for vid, q in want.items():
            pl = plines[vid]
            if pl.received_quantity + q > pl.quantity:
                raise ValidationFailure(f"Over-receipt: {pl.quantity - pl.received_quantity} still due on line {pl.line_no}, "
                                        f"{q} offered.", code="over_receipt")
    batches = {i: _batch_for(company, ln.variant_id, ln.batch_number, ln.expiry_on) if ln.batch_number else None
               for i, ln in enumerate(clean)}
    total = sum((ln.quantity * ln.unit_cost for ln in clean), ZERO).quantize(FOUR, rounding=ROUND_HALF_UP)
    gr = GoodsReceipt.objects.unscoped().create(
        company=company, branch=branch, supplier=supplier, purchase_order=po, location=location, client_key=key, request_hash=h,
        supplier_ref=supplier_ref, memo=memo, received_at=received_at, total_value=total, received_by=actor,
        reference=numbering.allocate(company=company, doc_type="goods_receipt", branch=branch))
    GoodsReceiptLine.objects.unscoped().bulk_create([
        GoodsReceiptLine(receipt=gr, line_no=i, variant_id=ln.variant_id, quantity=ln.quantity, unit_cost=ln.unit_cost,
                         ordered_unit_cost=plines[ln.variant_id].unit_cost if po is not None else None,
                         batch=batches[i - 1], packaging_id=ln.packaging_id, packaging_name=ln.packaging_name, factor=ln.factor,
                         pack_quantity=ln.pack_quantity, pack_unit_cost=ln.pack_unit_cost)
        for i, ln in enumerate(clean, 1)])
    move = ledger.post_move(
        actor=actor, company=company, branch=branch, move_type="receipt", source_type="goods_receipt", source_id=str(gr.pk),
        posted_at=received_at, memo=gr.reference,
        lines=[ledger.Line(variant_id=ln.variant_id, quantity=ln.quantity, to_location_id=location.pk, unit_cost=ln.unit_cost,
                           batch_id=batches[i].pk if batches[i] else None) for i, ln in enumerate(clean)])
    if total > 0:
        post_entry(actor=actor, company=company, branch=branch, entry_date=received_at.date(), source_type="goods_receipt",
                   source_id=str(gr.pk), memo=gr.reference,
                   lines=[JLine(accts.inventory_id, debit=total, description=gr.reference),
                          JLine(accts.grni_id, credit=total, description=gr.reference)])
    for ln in clean:
        if po is not None:
            PurchaseOrderLine.objects.unscoped().filter(pk=plines[ln.variant_id].pk).update(received_quantity=F("received_quantity") + ln.quantity)
    audit.record(action="purchasing.receipt.posted", actor=actor, obj=gr,
                 extra={"move": move.reference, "total": str(total), "order": po.reference if po else None})
    return gr


def reverse_receipt(*, actor, receipt: GoodsReceipt, reason: str) -> GoodsReceiptReversal:
    """Undo a receipt: the stock leaves again (refused if it has already been sold or moved), the accrual is reversed and
    the order's received quantities reopen. Not allowed once the order is closed."""
    rbac.require_perm(actor, REVERSE, receipt.company_id, receipt.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse a receipt.", code="reason_required")
    with transaction.atomic():
        GoodsReceipt.objects.unscoped().select_for_update().get(pk=receipt.pk)  # serialise concurrent reversals
        if GoodsReceiptReversal.objects.unscoped().filter(receipt=receipt).exists():
            raise Conflict("This receipt has already been reversed.", code="already_reversed")
        from apps.purchasing.services.bills import billed_quantity
        if any(billed_quantity(rl.pk) > 0 for rl in GoodsReceiptLine.objects.unscoped().filter(receipt=receipt)):
            raise Conflict("This receipt has been billed. Reverse the supplier bill first.", code="receipt_billed")
        from apps.purchasing.models import LandedCost
        if LandedCost.objects.unscoped().filter(receipt=receipt, reversal__isnull=True).exists():
            raise Conflict("Landed cost has been added to this receipt. Reverse it first.", code="receipt_has_landed_cost")
        po = receipt.purchase_order
        if po is not None and PurchaseOrder.objects.unscoped().get(pk=po.pk).status == "completed":
            raise Conflict("The order is closed, so its receipts can no longer be reversed.", code="order_closed")
        move = StockMove.objects.unscoped().get(company_id=receipt.company_id, source_type="goods_receipt", source_id=str(receipt.pk),
                                                move_type="receipt")
        ledger.reverse_move(actor=actor, move=move, reason=reason.strip())
        entry = JournalEntry.objects.unscoped().filter(source_type="goods_receipt", source_id=str(receipt.pk), company_id=receipt.company_id).first()
        if entry is not None:
            reverse_entry(actor=actor, entry=entry, reason=reason.strip(), entry_date=entry.entry_date)
        if po is not None:
            for ln in GoodsReceiptLine.objects.unscoped().filter(receipt=receipt):
                PurchaseOrderLine.objects.unscoped().filter(order=po, variant_id=ln.variant_id).update(
                    received_quantity=F("received_quantity") - ln.quantity)
        rev = GoodsReceiptReversal.objects.unscoped().create(receipt=receipt, reason=reason.strip()[:500], reversed_by=actor)
        audit.record(action="purchasing.receipt.reversed", actor=actor, obj=receipt, extra={"reason": reason.strip()[:500]})
    return rev
