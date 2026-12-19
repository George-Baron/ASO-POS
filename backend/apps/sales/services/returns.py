"""Raise, approve and complete a customer return.

* ``create_return`` checks the quantities against what the sale still has returnable (counting returns already pending, so
  two people cannot both return the same goods) and writes a draft. Idempotent on ``(company, client_key)``.
* ``submit_return`` asks for approval on the refund value; with no approval policy it fails closed.
* ``complete_return`` runs once the return is approved: goods back into the till's stock location at the cost they left at,
  revenue and tax reversed, the refund paid from the cash or bank account.
A refund can only go back by a method the customer paid with, and never more than they paid by it (net of earlier refunds)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounting.services.posting import JLine, post_entry
from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, numbering, rbac, workflow
from apps.inventory.models import StockMoveLine
from apps.inventory.services.ledger import Line, post_move
from apps.sales.models import (
    PostingAccounts,
    Sale,
    SaleLine,
    SalePayment,
    SaleReturn,
    SaleReturnLine,
    SaleVoid,
)

CREATE, COMPLETE = "sales.refund.create", "sales.refund.complete"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)
HOLDING = ("draft", "submitted", "pending_approval", "approved", "processing", "partially_completed", "completed")  # not rejected / cancelled


@dataclass(frozen=True)
class ReturnLineIn:
    sale_line_id: int
    quantity: Decimal


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def _dec(value, label: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_quantity") from None
    if not d.is_finite() or d != _q(d):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code="bad_quantity")
    return d


def returned_quantities(sale_id: int) -> dict[int, Decimal]:
    rows = (SaleReturnLine.objects.filter(sale_return__sale_id=sale_id, sale_return__status__in=HOLDING)
            .values("sale_line_id").annotate(q=Sum("quantity")))
    return {r["sale_line_id"]: r["q"] for r in rows}


def refundable_by_method(sale_id: int) -> dict[str, Decimal]:
    """What may still go back by each method: paid by it, less refunds already raised against it."""
    paid = {"cash": ZERO, "bank": ZERO}
    for p in SalePayment.objects.unscoped().filter(sale_id=sale_id):
        paid["cash" if p.method == "cash" else "bank"] += p.amount
    for r in SaleReturn.objects.unscoped().filter(sale_id=sale_id, status__in=HOLDING):
        paid[r.refund_method] -= r.total_value
    return paid


def _hash(sale_id, method, reason, lines) -> str:
    return hashlib.sha256(json.dumps([sale_id, method, reason, sorted([ln.sale_line_id, f"{ln.quantity:.4f}"] for ln in lines)],
                                     sort_keys=True).encode()).hexdigest()


def create_return(*, actor, sale: Sale, client_key: str, reason: str, refund_method: str, lines: list[ReturnLineIn]) -> tuple[SaleReturn, bool]:
    rbac.require_perm(actor, CREATE, sale.company_id, sale.branch_id)
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("client_key is required (at most 64 characters).", code="client_key_required")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("A reason is required for a return.", code="reason_required")
    if refund_method not in ("cash", "bank"):
        raise ValidationFailure("Refund method must be cash or bank.", code="bad_refund_method")
    if not lines:
        raise ValidationFailure("Choose at least one item to return.", code="no_lines")
    if len({ln.sale_line_id for ln in lines}) != len(lines):
        raise ValidationFailure("Each sale line can appear once.", code="duplicate_line")
    qty = [(ln.sale_line_id, _dec(ln.quantity, f"Quantity for line {ln.sale_line_id}")) for ln in lines]
    h = _hash(sale.pk, refund_method, reason, [ReturnLineIn(i, q) for i, q in qty])

    existing = SaleReturn.objects.unscoped().filter(company_id=sale.company_id, client_key=key).first()
    if existing is not None:
        if existing.request_hash != h:
            raise Conflict("This client_key was already used for a different return.", code="idempotency_conflict")
        return existing, False

    with transaction.atomic():
        Sale.objects.unscoped().select_for_update().get(pk=sale.pk)  # one return at a time per sale, so quantities cannot double-book
        if SaleVoid.objects.unscoped().filter(sale=sale).exists():
            raise Conflict("This sale was voided, so there is nothing to return.", code="sale_voided")
        sale_lines = {sl.pk: sl for sl in SaleLine.objects.unscoped().filter(sale=sale)}
        done = returned_quantities(sale.pk)
        rules = catalog_sel.stock_rules({sl.variant_id for sl in sale_lines.values()})
        rows, subtotal, tax = [], ZERO, ZERO
        for line_id, q in qty:
            sl = sale_lines.get(line_id)
            if sl is None:
                raise ValidationFailure(f"Line {line_id} is not on this sale.", code="not_on_sale")
            if q <= 0:
                raise ValidationFailure("Quantities to return must be above zero.", code="bad_quantity")
            r = rules.get(sl.variant_id)
            if r is not None and (r.track_batches or r.track_expiry):
                raise ValidationFailure("Batch or expiry tracked products cannot be returned through this screen yet.", code="batch_tracked")
            left = sl.quantity - done.get(sl.pk, ZERO)
            if q > left:
                raise ValidationFailure(f"Line {sl.line_no}: only {left:f} can still be returned.", code="over_return",
                                        extra={"line": sl.line_no, "returnable": str(left)})
            if q == left:  # the last of a line takes whatever is left, so rounding never leaves a remainder behind
                net_left = sl.net_amount - sum((x.net_amount for x in SaleReturnLine.objects.filter(sale_line=sl, sale_return__status__in=HOLDING)), ZERO)
                tax_left = sl.tax_amount - sum((x.tax_amount for x in SaleReturnLine.objects.filter(sale_line=sl, sale_return__status__in=HOLDING)), ZERO)
                net, tx = net_left, tax_left
            else:
                net, tx = _q(sl.net_amount * q / sl.quantity), _q(sl.tax_amount * q / sl.quantity)
            rows.append((sl, q, net, tx))
            subtotal += net
            tax += tx
        total = subtotal + tax
        if total <= 0:
            raise ValidationFailure("The refund must be above zero.", code="bad_total")
        room = refundable_by_method(sale.pk)[refund_method]
        if total > room:
            raise ValidationFailure(f"Only {max(room, ZERO):f} can still be refunded by {'cash' if refund_method == 'cash' else 'card or transfer'}; "
                                    "the customer did not pay that much that way.", code="refund_exceeds_payment", extra={"available": str(max(room, ZERO))})
        company = Company.objects.unscoped().get(pk=sale.company_id)
        try:
            with transaction.atomic():
                ret = SaleReturn.objects.unscoped().create(
                    company=company, branch_id=sale.branch_id, sale=sale, client_key=key, request_hash=h, reason=reason[:500],
                    refund_method=refund_method, subtotal=subtotal, tax_total=tax, total_value=total, created_by=actor,
                    reference=numbering.allocate(company=company, doc_type="sale_return", branch=sale.branch))
        except IntegrityError:  # a parallel request with the same key won the race
            ex = SaleReturn.objects.unscoped().filter(company_id=sale.company_id, client_key=key).first()
            if ex is not None and ex.request_hash == h:
                return ex, False
            raise Conflict("This client_key was already used for a different return.", code="idempotency_conflict") from None
        SaleReturnLine.objects.bulk_create([SaleReturnLine(sale_return=ret, sale_line=sl, quantity=q, net_amount=n, tax_amount=t) for sl, q, n, t in rows])
    audit.record(action="sales.return.created", actor=actor, obj=ret, after={"sale": sale.receipt_no, "total": str(total), "method": refund_method})
    return ret, True


def submit_return(*, actor, ret: SaleReturn):
    rbac.require_perm(actor, CREATE, ret.company_id, ret.branch_id)
    return workflow.request_approval(ret, actor=actor, amount=ret.total_value, currency=ret.sale.currency,
                                     summary=f"Refund {ret.reference} on receipt {ret.sale.receipt_no}")


def cancel_return(*, actor, ret: SaleReturn, reason: str) -> None:
    rbac.require_perm(actor, CREATE, ret.company_id, ret.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to cancel.", code="reason_required")
    workflow.transition(ret, "cancelled", actor=actor, reason=reason.strip())


def complete_return(*, actor, ret: SaleReturn) -> tuple[SaleReturn, bool]:
    """Pay out an approved refund. Replaying a completed one changes nothing."""
    rbac.require_perm(actor, COMPLETE, ret.company_id, ret.branch_id)
    with transaction.atomic():
        ret = SaleReturn.objects.unscoped().select_for_update().get(pk=ret.pk)
        if ret.status == "completed":
            return ret, False
        if ret.status != "approved":
            raise Conflict(f"Only an approved return can be paid out; this one is {ret.status}.", code="not_approved")
        accts = PostingAccounts.objects.unscoped().filter(company_id=ret.company_id).first()
        if accts is None:
            raise Conflict("Refunds cannot be posted until the sales accounts are set up.", code="posting_accounts_missing")
        sale = Sale.objects.unscoped().select_related("terminal", "branch").get(pk=ret.sale_id)
        lines = list(SaleReturnLine.objects.select_related("sale_line").filter(sale_return=ret).order_by("pk"))
        when = timezone.now()
        workflow.transition(ret, "processing", actor=actor)
        company = Company.objects.unscoped().get(pk=ret.company_id)
        move = post_move(
            actor=actor, company=company, branch=sale.branch, move_type="receipt", source_type="sale_return", source_id=str(ret.pk),
            posted_at=when, memo=ret.reference,
            lines=[Line(variant_id=ln.sale_line.variant_id, quantity=ln.quantity * ln.sale_line.factor,  # packs back to base units
                        to_location_id=sale.terminal.stock_location_id,
                        unit_cost=_q(ln.sale_line.cost_amount / ln.sale_line.base_quantity) if ln.sale_line.base_quantity else ZERO)
                   for ln in lines])
        cost_total = sum((ml.cost_amount for ml in StockMoveLine.objects.unscoped().filter(move=move)), ZERO)
        pay_acct = accts.cash_id if ret.refund_method == "cash" else accts.bank_id
        jl = [JLine(pay_acct, credit=ret.total_value, description=ret.reference)]
        if ret.subtotal > 0:
            jl.append(JLine(accts.revenue_id, debit=ret.subtotal, description=ret.reference))
        if ret.tax_total > 0:
            jl.append(JLine(accts.vat_payable_id, debit=ret.tax_total, description=ret.reference))
        if cost_total > 0:
            jl += [JLine(accts.inventory_id, debit=cost_total, description=ret.reference), JLine(accts.cogs_id, credit=cost_total, description=ret.reference)]
        post_entry(actor=actor, company=company, branch=sale.branch, entry_date=timezone.localdate(when), source_type="sale_return",
                   source_id=str(ret.pk), lines=jl, memo=ret.reference)
        ret.cost_total, ret.completed_by, ret.completed_at = cost_total, actor, when
        ret.save(update_fields=["cost_total", "completed_by", "completed_at"])
        workflow.transition(ret, "completed", actor=actor)
    audit.record(action="sales.return.completed", actor=actor, obj=ret, after={"total": str(ret.total_value), "method": ret.refund_method, "cost": str(cost_total)})
    return ret, True
