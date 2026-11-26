"""Supplier bills and payments (accounts payable). A bill is matched line by line to goods already received (three-way match:
order, receipt, invoice): it cannot bill more than was received and not yet billed, and a price that differs from the receipt
needs its own permission. Posting: debit the receipt accrual at receipt cost, debit or credit price variance for any
difference, credit what we owe the supplier. Nothing is edited: a bill or payment is undone by a reversal."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.accounting.models import Account, JournalEntry
from apps.accounting.services.posting import JLine, post_entry, reverse_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac
from apps.purchasing.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    PurchasingAccounts,
    Supplier,
    SupplierBill,
    SupplierBillLine,
    SupplierBillReversal,
    SupplierPayment,
    SupplierPaymentReversal,
)

BILL, VARIANCE, BILL_REVERSE = "purchasing.bill.create", "purchasing.bill.accept_variance", "purchasing.bill.reverse"
PAY, PAY_REVERSE = "purchasing.payment.create", "purchasing.payment.reverse"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)
MAX_LINES = 500


@dataclass(frozen=True)
class BillLineIn:
    receipt_line_id: int
    quantity: Decimal
    unit_cost: Decimal


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code=code)
    return d


def _q(x: Decimal) -> Decimal:
    return x.quantize(FOUR, rounding=ROUND_HALF_UP)


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), default=str).encode()).hexdigest()


def _key(client_key) -> str:
    k = (client_key or "").strip()
    if not k or len(k) > 64:
        raise ValidationFailure("A client key of 1 to 64 characters is required.", code="client_key_required")
    return k


def billed_quantity(receipt_line_id: int) -> Decimal:
    """Quantity of a receipt line already on a bill that has not been reversed."""
    return SupplierBillLine.objects.unscoped().filter(receipt_line_id=receipt_line_id, bill__reversal__isnull=True) \
        .aggregate(t=Sum("quantity"))["t"] or ZERO


def paid_amount(bill_id: int) -> Decimal:
    return SupplierPayment.objects.unscoped().filter(bill_id=bill_id, reversal__isnull=True).aggregate(t=Sum("amount"))["t"] or ZERO


def create_bill(*, actor, company: Company, branch: Branch, supplier: Supplier, supplier_invoice_no: str, invoice_date: date,
                client_key: str, lines: list[BillLineIn], memo: str = "") -> SupplierBill:
    rbac.require_perm(actor, BILL, company.pk, branch.pk)
    key = _key(client_key)
    inv_no = (supplier_invoice_no or "").strip()
    if not inv_no or len(inv_no) > 100:
        raise ValidationFailure("The supplier's invoice number is required.", code="invoice_no_required")
    if branch.company_id != company.pk or supplier.company_id != company.pk:
        raise ValidationFailure("Branch and supplier must belong to the company.", code="company_mismatch")
    if not lines:
        raise ValidationFailure("A bill needs at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per bill.", code="too_many_lines")
    clean = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        q = _dec(ln.quantity, n + "quantity", "bad_quantity")
        c = _dec(ln.unit_cost, n + "unit cost", "bad_unit_cost")
        if q <= 0:
            raise ValidationFailure(n + "quantity must be greater than zero.", code="bad_quantity")
        if c < 0:
            raise ValidationFailure(n + "unit cost cannot be negative.", code="bad_unit_cost")
        clean.append(BillLineIn(ln.receipt_line_id, q, c))
    if len({c.receipt_line_id for c in clean}) != len(clean):
        raise ValidationFailure("The same receipt line is on the bill twice.", code="duplicate_line")
    h = _digest(company.pk, branch.pk, supplier.pk, inv_no.lower(), invoice_date, [[c.receipt_line_id, str(c.quantity), str(c.unit_cost)] for c in clean])
    ex = SupplierBill.objects.unscoped().filter(company=company, client_key=key).first()
    if ex is not None:
        if ex.request_hash != h:
            raise Conflict("This client key was already used for a different bill.", code="idempotency_conflict")
        return ex
    if SupplierBill.objects.unscoped().filter(company=company, supplier=supplier, supplier_invoice_no__iexact=inv_no).exists():
        raise Conflict(f"Invoice {inv_no} from this supplier is already recorded.", code="duplicate_invoice")
    accts = PurchasingAccounts.objects.unscoped().filter(company=company).first()
    if accts is None or accts.payable_id is None:
        raise Conflict("Set the accounts payable account before entering supplier bills.", code="payable_account_missing")
    try:
        with transaction.atomic():
            return _post_bill(actor, company, branch, supplier, inv_no, invoice_date, key, h, (memo or "").strip()[:500], clean, accts)
    except IntegrityError as e:
        if "uniq_bill_client_key" in str(e) and (ex := SupplierBill.objects.unscoped().filter(company=company, client_key=key).first()):
            return ex
        if "uniq_bill_supplier_invoice" in str(e):
            raise Conflict(f"Invoice {inv_no} from this supplier is already recorded.", code="duplicate_invoice") from None
        raise


def _post_bill(actor, company, branch, supplier, inv_no, invoice_date, key, h, memo, clean, accts) -> SupplierBill:
    ids = [c.receipt_line_id for c in clean]
    rlines = {rl.pk: rl for rl in GoodsReceiptLine.objects.unscoped().select_related("receipt").filter(pk__in=ids)}
    # lock the receipts so two bills cannot both take the same quantity
    list(GoodsReceipt.objects.unscoped().select_for_update().filter(pk__in={rl.receipt_id for rl in rlines.values()}).order_by("pk"))
    grni_total = total = ZERO
    prepared = []
    for i, c in enumerate(clean, 1):
        n = f"Line {i}: "
        rl = rlines.get(c.receipt_line_id)
        if rl is None or rl.receipt.company_id != company.pk:
            raise ValidationFailure(n + "unknown receipt line.", code="unknown_receipt_line")
        r = rl.receipt
        if r.branch_id != branch.pk or r.supplier_id != supplier.pk:
            raise ValidationFailure(n + "that receipt is from another branch or supplier.", code="receipt_mismatch")
        if hasattr(r, "reversal"):
            raise Conflict(n + f"receipt {r.reference} was reversed.", code="receipt_reversed")
        left = rl.quantity - billed_quantity(rl.pk)
        if c.quantity > left:
            raise ValidationFailure(n + f"only {left} of receipt {r.reference} line {rl.line_no} is left to bill; {c.quantity} offered.",
                                    code="over_billing")
        grni_total += _q(rl.unit_cost * c.quantity)
        total += _q(c.unit_cost * c.quantity)
        prepared.append((i, rl, c))
    variance = total - grni_total
    if total <= 0:
        raise ValidationFailure("A bill must be for more than zero.", code="zero_bill")
    if variance != 0:
        rbac.require_perm(actor, VARIANCE, company.pk, branch.pk)  # a price that differs from what was received needs its own right
        if accts.price_variance_id is None:
            raise Conflict("Set the price variance account before accepting a bill whose price differs from the receipt.",
                           code="variance_account_missing")
    bill = SupplierBill.objects.unscoped().create(
        company=company, branch=branch, supplier=supplier, supplier_invoice_no=inv_no, invoice_date=invoice_date,
        due_date=invoice_date + timedelta(days=supplier.payment_terms_days), client_key=key, request_hash=h, memo=memo,
        total=total, variance_total=variance, created_by=actor,
        reference=numbering.allocate(company=company, doc_type="supplier_bill", branch=branch))
    SupplierBillLine.objects.unscoped().bulk_create([
        SupplierBillLine(bill=bill, line_no=i, receipt_line=rl, variant_id=rl.variant_id, quantity=c.quantity, unit_cost=c.unit_cost,
                         receipt_unit_cost=rl.unit_cost) for i, rl, c in prepared])
    jl = [JLine(accts.grni_id, debit=grni_total, description=bill.reference)]
    if variance > 0:
        jl.append(JLine(accts.price_variance_id, debit=variance, description=bill.reference))
    elif variance < 0:
        jl.append(JLine(accts.price_variance_id, credit=-variance, description=bill.reference))
    jl.append(JLine(accts.payable_id, credit=total, description=f"{bill.reference} {supplier.code} {inv_no}"))
    post_entry(actor=actor, company=company, branch=branch, entry_date=invoice_date, source_type="supplier_bill", source_id=str(bill.pk),
               memo=bill.reference, lines=jl)
    audit.record(action="purchasing.bill.posted", actor=actor, obj=bill,
                 extra={"total": str(total), "variance": str(variance), "supplier_invoice": inv_no})
    return bill


def reverse_bill(*, actor, bill: SupplierBill, reason: str) -> SupplierBillReversal:
    rbac.require_perm(actor, BILL_REVERSE, bill.company_id, bill.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse a bill.", code="reason_required")
    with transaction.atomic():
        SupplierBill.objects.unscoped().select_for_update().get(pk=bill.pk)
        if SupplierBillReversal.objects.unscoped().filter(bill=bill).exists():
            raise Conflict("This bill has already been reversed.", code="already_reversed")
        if paid_amount(bill.pk) > 0:
            raise Conflict("This bill has payments. Reverse the payments first.", code="has_payments")
        entry = JournalEntry.objects.unscoped().filter(company_id=bill.company_id, source_type="supplier_bill", source_id=str(bill.pk)).first()
        if entry is not None:
            reverse_entry(actor=actor, entry=entry, reason=reason.strip(), entry_date=entry.entry_date)
        rev = SupplierBillReversal.objects.unscoped().create(bill=bill, reason=reason.strip()[:500], reversed_by=actor)
        audit.record(action="purchasing.bill.reversed", actor=actor, obj=bill, extra={"reason": reason.strip()[:500]})
    return rev


def pay_bill(*, actor, bill: SupplierBill, paid_from: Account, amount, paid_at: date, client_key: str, payment_ref: str = "") -> SupplierPayment:
    rbac.require_perm(actor, PAY, bill.company_id, bill.branch_id)
    key = _key(client_key)
    amt = _dec(amount, "Amount", "bad_amount")
    if amt <= 0:
        raise ValidationFailure("The amount must be greater than zero.", code="bad_amount")
    if paid_from.company_id != bill.company_id or paid_from.type != "asset" or not paid_from.is_postable or not paid_from.is_active:
        raise ValidationFailure("Pay from an active cash or bank (asset) account of this company.", code="bad_paid_from")
    ref = (payment_ref or "").strip()[:100]
    h = _digest(bill.pk, paid_from.pk, str(amt), paid_at, ref)
    ex = SupplierPayment.objects.unscoped().filter(company_id=bill.company_id, client_key=key).first()
    if ex is not None:
        if ex.request_hash != h:
            raise Conflict("This client key was already used for a different payment.", code="idempotency_conflict")
        return ex
    accts = PurchasingAccounts.objects.unscoped().filter(company_id=bill.company_id).first()
    if accts is None or accts.payable_id is None:
        raise Conflict("Set the accounts payable account before paying bills.", code="payable_account_missing")
    try:
        with transaction.atomic():
            locked = SupplierBill.objects.unscoped().select_for_update().get(pk=bill.pk)
            if SupplierBillReversal.objects.unscoped().filter(bill=locked).exists():
                raise Conflict("This bill was reversed; it cannot be paid.", code="bill_reversed")
            owing = locked.total - paid_amount(locked.pk)
            if amt > owing:
                raise ValidationFailure(f"This bill has {owing} left to pay; {amt} offered.", code="overpayment")
            pay = SupplierPayment.objects.unscoped().create(
                company_id=bill.company_id, branch_id=bill.branch_id, bill=locked, paid_from=paid_from, amount=amt, paid_at=paid_at,
                payment_ref=ref, client_key=key, request_hash=h, created_by=actor,
                reference=numbering.allocate(company=Company.objects.unscoped().get(pk=bill.company_id), doc_type="supplier_payment",
                                             branch=Branch.objects.unscoped().get(pk=bill.branch_id)))
            post_entry(actor=actor, company=Company.objects.unscoped().get(pk=bill.company_id), branch=Branch.objects.unscoped().get(pk=bill.branch_id),
                       entry_date=paid_at, source_type="supplier_payment", source_id=str(pay.pk), memo=pay.reference,
                       lines=[JLine(accts.payable_id, debit=amt, description=f"{pay.reference} {locked.reference}"),
                              JLine(paid_from.pk, credit=amt, description=ref or pay.reference)])
            audit.record(action="purchasing.payment.posted", actor=actor, obj=pay, extra={"bill": locked.reference, "amount": str(amt)})
            return pay
    except IntegrityError as e:
        if "uniq_payment_client_key" in str(e) and (ex := SupplierPayment.objects.unscoped().filter(company_id=bill.company_id, client_key=key).first()):
            return ex
        raise


def reverse_payment(*, actor, payment: SupplierPayment, reason: str) -> SupplierPaymentReversal:
    rbac.require_perm(actor, PAY_REVERSE, payment.company_id, payment.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse a payment.", code="reason_required")
    with transaction.atomic():
        SupplierPayment.objects.unscoped().select_for_update().get(pk=payment.pk)
        if SupplierPaymentReversal.objects.unscoped().filter(payment=payment).exists():
            raise Conflict("This payment has already been reversed.", code="already_reversed")
        entry = JournalEntry.objects.unscoped().filter(company_id=payment.company_id, source_type="supplier_payment", source_id=str(payment.pk)).first()
        if entry is not None:
            reverse_entry(actor=actor, entry=entry, reason=reason.strip(), entry_date=entry.entry_date)
        rev = SupplierPaymentReversal.objects.unscoped().create(payment=payment, reason=reason.strip()[:500], reversed_by=actor)
        audit.record(action="purchasing.payment.reversed", actor=actor, obj=payment, extra={"reason": reason.strip()[:500]})
    return rev
