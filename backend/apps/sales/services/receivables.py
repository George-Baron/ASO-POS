"""Customer invoices and receipts (accounts receivable).

An invoice is raised from a customer order (not a cancelled one), once: while a live invoice exists the order cannot be invoiced
again. Posting: debit what customers owe, credit sales revenue (before tax) and VAT payable. It does not touch stock or cost of
sales, so goods already rung up at the till must not be invoiced as well. The due date is the invoice date plus the payment
terms the writer chooses (0 means due on the invoice date). A receipt is money against one invoice, part or all, into a cash or
bank account. Nothing is edited: an invoice or receipt is undone by a reversal.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.accounting.models import Account, JournalEntry
from apps.accounting.services.posting import JLine, post_entry, reverse_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, numbering, rbac
from apps.sales.models import (
    CustomerReceipt,
    CustomerReceiptReversal,
    PostingAccounts,
    SalesInvoice,
    SalesInvoiceLine,
    SalesInvoiceReversal,
    SalesOrder,
    SalesOrderLine,
)
from apps.sales.services import credit

CREATE, REVERSE = "sales.invoice.create", "sales.invoice.reverse"
RECEIVE, RECEIVE_REVERSE = "sales.receipt.create", "sales.receipt.reverse"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)
MAX_TERMS = 365


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), default=str).encode()).hexdigest()


def _key(k) -> str:
    k = (k or "").strip()
    if not k or len(k) > 64:
        raise ValidationFailure("A client key of 1 to 64 characters is required.", code="client_key_required")
    return k


def set_receivable_account(*, actor, company: Company, account: Account) -> PostingAccounts:
    rbac.require_perm(actor, "sales.setup.manage", company.pk)
    if account.company_id != company.pk or account.type != "asset" or not account.is_postable or not account.is_active:
        raise ValidationFailure("Pick an active, postable asset account of this company.", code="account_type_mismatch")
    with transaction.atomic():
        row = PostingAccounts.objects.unscoped().select_for_update().filter(company=company).first()
        if row is None:
            raise Conflict("Set the till sales accounts first.", code="posting_accounts_missing")
        before = row.receivable_id
        row.receivable = account
        row.save(update_fields=["receivable", "updated_at"])
        audit.record(action="sales.receivable_account.set", actor=actor, obj=row, before={"receivable": before}, after={"receivable": account.pk})
    return row


def _accounts(company_id: int) -> PostingAccounts:
    a = PostingAccounts.objects.unscoped().filter(company_id=company_id).first()
    if a is None or a.receivable_id is None:
        raise Conflict("Set the accounts receivable account before invoicing.", code="receivable_account_missing")
    return a


def paid_amount(invoice_id: int) -> Decimal:
    return CustomerReceipt.objects.unscoped().filter(invoice_id=invoice_id, reversal__isnull=True).aggregate(t=Sum("amount"))["t"] or ZERO


def create_invoice(*, actor, order: SalesOrder, invoice_date: date, terms_days: int, client_key: str, memo: str = "") -> tuple[SalesInvoice, bool]:
    rbac.require_perm(actor, CREATE, order.company_id, order.branch_id)
    key = _key(client_key)
    if not isinstance(terms_days, int) or isinstance(terms_days, bool) or not 0 <= terms_days <= MAX_TERMS:
        raise ValidationFailure(f"Payment terms must be 0 to {MAX_TERMS} days.", code="bad_terms")
    h = _digest(order.pk, invoice_date, terms_days)
    ex = SalesInvoice.objects.unscoped().filter(company_id=order.company_id, client_key=key).first()
    if ex is not None:
        if ex.request_hash != h:
            raise Conflict("This client key was already used for a different invoice.", code="idempotency_conflict")
        return ex, False
    accts = _accounts(order.company_id)
    try:
        with transaction.atomic():
            o = SalesOrder.objects.unscoped().select_for_update().select_related("company", "branch").get(pk=order.pk)
            if o.status == "cancelled":
                raise Conflict("A cancelled order cannot be invoiced.", code="order_cancelled")
            if o.status == "awaiting_approval":
                raise Conflict("This order is waiting for approval and cannot be invoiced yet.", code="awaiting_approval")
            terms = credit.terms_for(o.company_id, o.customer_id)
            if terms is not None and terms.on_hold:
                raise Conflict(f"This customer is on hold: {terms.hold_reason}", code="customer_on_hold")
            if SalesInvoice.objects.unscoped().filter(order=o, reversal__isnull=True).exists():
                raise Conflict("This order already has an invoice. Reverse it first to invoice again.", code="already_invoiced")
            inv = SalesInvoice.objects.unscoped().create(
                company=o.company, branch=o.branch, order=o, customer_id=o.customer_id, customer_name=o.customer_name, invoice_date=invoice_date,
                due_date=invoice_date + timedelta(days=terms_days), client_key=key, request_hash=h, memo=(memo or "").strip()[:500],
                subtotal=o.subtotal, tax_total=o.tax_total, total=o.total, created_by=actor, sales_rep=o.sales_rep,
                reference=numbering.allocate(company=o.company, doc_type="invoice", branch=o.branch))
            SalesInvoiceLine.objects.unscoped().bulk_create([
                SalesInvoiceLine(invoice=inv, line_no=ln.line_no, sku=ln.sku, name=ln.name, quantity=ln.quantity, unit_price=ln.unit_price,
                                 discount_percent=ln.discount_percent, tax_rate=ln.tax_rate, line_subtotal=ln.line_subtotal, line_tax=ln.line_tax)
                for ln in SalesOrderLine.objects.unscoped().filter(order=o)])
            jl = [JLine(accts.receivable_id, debit=inv.total, description=f"{inv.reference} {inv.customer_name}"[:200])]
            if inv.subtotal > 0:
                jl.append(JLine(accts.revenue_id, credit=inv.subtotal, description=inv.reference))
            if inv.tax_total > 0:
                jl.append(JLine(accts.vat_payable_id, credit=inv.tax_total, description=inv.reference))
            post_entry(actor=actor, company=o.company, branch=o.branch, entry_date=invoice_date, source_type="sales_invoice", source_id=str(inv.pk),
                       memo=inv.reference, lines=jl)
            audit.record(action="sales.invoice.posted", actor=actor, obj=inv, extra={"total": str(inv.total), "order": o.reference})
            return inv, True
    except IntegrityError as e:
        if "uniq_sinv_client_key" in str(e) and (ex := SalesInvoice.objects.unscoped().filter(company_id=order.company_id, client_key=key).first()):
            return ex, False
        raise


def reverse_invoice(*, actor, invoice: SalesInvoice, reason: str) -> SalesInvoiceReversal:
    rbac.require_perm(actor, REVERSE, invoice.company_id, invoice.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse an invoice.", code="reason_required")
    with transaction.atomic():
        SalesInvoice.objects.unscoped().select_for_update().get(pk=invoice.pk)
        if SalesInvoiceReversal.objects.unscoped().filter(invoice=invoice).exists():
            raise Conflict("This invoice has already been reversed.", code="already_reversed")
        if paid_amount(invoice.pk) > 0:
            raise Conflict("This invoice has receipts. Reverse the receipts first.", code="has_receipts")
        entry = JournalEntry.objects.unscoped().filter(company_id=invoice.company_id, source_type="sales_invoice", source_id=str(invoice.pk)).first()
        if entry is not None:
            reverse_entry(actor=actor, entry=entry, reason=reason.strip(), entry_date=entry.entry_date)
        rev = SalesInvoiceReversal.objects.unscoped().create(invoice=invoice, reason=reason.strip()[:500], reversed_by=actor)
        audit.record(action="sales.invoice.reversed", actor=actor, obj=invoice, extra={"reason": reason.strip()[:500]})
    return rev


def receive_payment(*, actor, invoice: SalesInvoice, deposited_to: Account, amount, received_at: date, client_key: str,
                    payment_ref: str = "") -> tuple[CustomerReceipt, bool]:
    rbac.require_perm(actor, RECEIVE, invoice.company_id, invoice.branch_id)
    key = _key(client_key)
    try:
        amt = Decimal(str(amount))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("Amount must be a number.", code="bad_amount") from None
    if not amt.is_finite() or amt != amt.quantize(FOUR, rounding=ROUND_HALF_UP) or amt <= 0:
        raise ValidationFailure("The amount must be above zero with at most 4 decimals.", code="bad_amount")
    if deposited_to.company_id != invoice.company_id or deposited_to.type != "asset" or not deposited_to.is_postable or not deposited_to.is_active:
        raise ValidationFailure("Deposit to an active cash or bank (asset) account of this company.", code="bad_deposit_account")
    ref = (payment_ref or "").strip()[:100]
    h = _digest(invoice.pk, deposited_to.pk, str(amt), received_at, ref)
    ex = CustomerReceipt.objects.unscoped().filter(company_id=invoice.company_id, client_key=key).first()
    if ex is not None:
        if ex.request_hash != h:
            raise Conflict("This client key was already used for a different receipt.", code="idempotency_conflict")
        return ex, False
    accts = _accounts(invoice.company_id)
    try:
        with transaction.atomic():
            inv = SalesInvoice.objects.unscoped().select_for_update().select_related("company", "branch").get(pk=invoice.pk)
            if SalesInvoiceReversal.objects.unscoped().filter(invoice=inv).exists():
                raise Conflict("This invoice was reversed; money cannot be received against it.", code="invoice_reversed")
            owing = inv.total - paid_amount(inv.pk)
            if amt > owing:
                raise ValidationFailure(f"This invoice has {owing} left to receive; {amt} offered.", code="overpayment")
            r = CustomerReceipt.objects.unscoped().create(
                company=inv.company, branch=inv.branch, invoice=inv, deposited_to=deposited_to, amount=amt, received_at=received_at,
                payment_ref=ref, client_key=key, request_hash=h, created_by=actor,
                reference=numbering.allocate(company=inv.company, doc_type="customer_receipt", branch=inv.branch))
            post_entry(actor=actor, company=inv.company, branch=inv.branch, entry_date=received_at, source_type="customer_receipt", source_id=str(r.pk),
                       memo=r.reference, lines=[JLine(deposited_to.pk, debit=amt, description=ref or r.reference),
                                                JLine(accts.receivable_id, credit=amt, description=f"{r.reference} {inv.reference}")])
            audit.record(action="sales.receipt.posted", actor=actor, obj=r, extra={"invoice": inv.reference, "amount": str(amt)})
            return r, True
    except IntegrityError as e:
        if "uniq_crcpt_client_key" in str(e) and (ex := CustomerReceipt.objects.unscoped().filter(company_id=invoice.company_id, client_key=key).first()):
            return ex, False
        raise


def reverse_receipt(*, actor, receipt: CustomerReceipt, reason: str) -> CustomerReceiptReversal:
    rbac.require_perm(actor, RECEIVE_REVERSE, receipt.company_id, receipt.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse a receipt.", code="reason_required")
    with transaction.atomic():
        CustomerReceipt.objects.unscoped().select_for_update().get(pk=receipt.pk)
        if CustomerReceiptReversal.objects.unscoped().filter(receipt=receipt).exists():
            raise Conflict("This receipt has already been reversed.", code="already_reversed")
        entry = JournalEntry.objects.unscoped().filter(company_id=receipt.company_id, source_type="customer_receipt", source_id=str(receipt.pk)).first()
        if entry is not None:
            reverse_entry(actor=actor, entry=entry, reason=reason.strip(), entry_date=entry.entry_date)
        rev = CustomerReceiptReversal.objects.unscoped().create(receipt=receipt, reason=reason.strip()[:500], reversed_by=actor)
        audit.record(action="sales.receipt.reversed", actor=actor, obj=receipt, extra={"reason": reason.strip()[:500]})
    return rev


BUCKETS = ("current", "1_30", "31_60", "61_90", "over_90")


def bucket_for(days_late: int) -> str:
    return "current" if days_late <= 0 else "1_30" if days_late <= 30 else "31_60" if days_late <= 60 else "61_90" if days_late <= 90 else "over_90"
