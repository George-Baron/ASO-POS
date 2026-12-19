"""Void a completed sale at the till, in the same shift, with a manager's PIN. See ``models/voids.py`` for why this is not a
workflow document. Everything the sale posted is reversed at the cost it left at; a sale with any return on it cannot be voided
and a voided sale cannot be returned."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounting.services.posting import JLine, post_entry
from apps.catalog.selectors import catalogue as catalog_sel
from apps.core import events
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company, User
from apps.core.services import audit, numbering, rbac
from apps.inventory.models import StockMoveLine
from apps.inventory.services.ledger import Line, post_move
from apps.sales.models import PostingAccounts, Sale, SalePayment, SaleReturn, SaleVoid, Shift
from apps.sales.services import cashiers as cashier_svc

VOID = "sales.sale.void"
SALE_VOIDED = "sales.sale_voided"
ZERO = Decimal(0)
FOUR = Decimal("0.0001")


def void_sale(*, device_company_id: int, device_branch_id: int, terminal_id: int, client_txn_id: str, cashier: User, manager_id: int,
              pin: str, reason: str, client_key: str) -> tuple[SaleVoid, bool]:
    """Returns ``(void, created)``. A replay with the same ``client_key`` returns the original."""
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("client_key is required (at most 64 characters).", code="client_key_required")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("A reason is required to void a sale.", code="reason_required")
    sale = Sale.objects.unscoped().select_related("terminal", "branch").filter(
        company_id=device_company_id, terminal_id=terminal_id, client_txn_id=client_txn_id).first()
    if sale is None:
        raise ValidationFailure("That sale has not reached the office yet. Wait for it to send, then void it.", code="sale_not_found")
    existing = SaleVoid.objects.unscoped().filter(company_id=device_company_id, client_key=key).first()
    if existing is not None:
        if existing.sale_id != sale.pk:
            raise Conflict("This client_key was already used for a different void.", code="idempotency_conflict")
        return existing, False
    # Same wrong-PIN answer for every failure, so a till cannot be used to probe who is a manager.
    manager = User.objects.filter(pk=manager_id, is_active=True).first()
    if (manager is None or not cashier_svc.verify_pin(device_company_id, manager_id, pin)
            or not rbac.has_perm(manager, VOID, device_company_id, device_branch_id)):
        raise ValidationFailure("Manager PIN not accepted.", code="invalid_pin")

    company = Company.objects.unscoped().get(pk=device_company_id)
    with transaction.atomic():
        sale = Sale.objects.unscoped().select_for_update().select_related("terminal", "branch").get(pk=sale.pk)
        if SaleVoid.objects.unscoped().filter(sale=sale).exists():
            raise Conflict("This sale is already voided.", code="already_voided")
        if SaleReturn.objects.unscoped().filter(sale=sale).exclude(status__in=("rejected", "cancelled")).exists():
            raise Conflict("This sale has a refund on it, so it cannot be voided.", code="has_refund")
        shift = Shift.objects.unscoped().filter(terminal_id=sale.terminal_id, closed_at__isnull=True).first()
        if shift is None or sale.sold_at < shift.opened_at:
            raise Conflict("A sale can only be voided while the shift it was made in is still open. Use a refund instead.", code="shift_closed")
        accts = PostingAccounts.objects.unscoped().filter(company_id=company.pk).first()
        if accts is None:
            raise Conflict("Voids cannot be posted until the sales accounts are set up.", code="posting_accounts_missing")
        lines = list(sale.lines.unscoped().order_by("line_no"))
        rules = catalog_sel.stock_rules({ln.variant_id for ln in lines})
        for ln in lines:
            r = rules.get(ln.variant_id)
            if r is not None and (r.track_batches or r.track_expiry):
                raise ValidationFailure("A sale with batch or expiry tracked products cannot be voided yet. Use a refund.", code="batch_tracked")
        paid = {"cash": ZERO, "bank": ZERO}
        for p in SalePayment.objects.unscoped().filter(sale=sale):
            paid["cash" if p.method == "cash" else "bank"] += p.amount
        net = sum((ln.net_amount for ln in lines), ZERO)
        tax = sum((ln.tax_amount for ln in lines), ZERO)
        total = net + tax
        if paid["cash"] + paid["bank"] != total:
            raise Conflict("The payments on this sale do not add up to its total, so it cannot be voided automatically.", code="payments_mismatch")
        when = timezone.now()
        reference = numbering.allocate(company=company, doc_type="sale_void", branch=sale.branch)
        move = post_move(
            actor=cashier, company=company, branch=sale.branch, move_type="receipt", source_type="sale_void", source_id=str(sale.pk),
            posted_at=when, memo=reference,
            lines=[Line(variant_id=ln.variant_id, quantity=ln.base_quantity, to_location_id=sale.terminal.stock_location_id,
                        unit_cost=(ln.cost_amount / ln.base_quantity).quantize(FOUR) if ln.base_quantity else ZERO) for ln in lines])
        cost_total = sum((ml.cost_amount for ml in StockMoveLine.objects.unscoped().filter(move=move)), ZERO)
        jl = []
        if paid["cash"] > 0:
            jl.append(JLine(accts.cash_id, credit=paid["cash"], description=reference))
        if paid["bank"] > 0:
            jl.append(JLine(accts.bank_id, credit=paid["bank"], description=reference))
        if net > 0:
            jl.append(JLine(accts.revenue_id, debit=net, description=reference))
        if tax > 0:
            jl.append(JLine(accts.vat_payable_id, debit=tax, description=reference))
        if cost_total > 0:
            jl += [JLine(accts.inventory_id, debit=cost_total, description=reference), JLine(accts.cogs_id, credit=cost_total, description=reference)]
        post_entry(actor=cashier, company=company, branch=sale.branch, entry_date=timezone.localdate(when), source_type="sale_void",
                   source_id=str(sale.pk), lines=jl, memo=reference)
        try:
            with transaction.atomic():
                voided = SaleVoid.objects.unscoped().create(
                    company=company, branch=sale.branch, sale=sale, reference=reference, client_key=key, reason=reason[:500], cashier=cashier,
                    authorised_by=manager, voided_at=when, total=total, cash_amount=paid["cash"], bank_amount=paid["bank"], cost_total=cost_total)
        except IntegrityError:
            ex = SaleVoid.objects.unscoped().filter(company_id=company.pk, client_key=key, sale=sale).first()
            if ex is not None:
                return ex, False
            raise
    events.emit(SALE_VOIDED, {"sale_id": sale.pk, "company_id": company.pk, "customer_id": sale.customer_id, "cashier_id": cashier.pk, "reference": reference})
    audit.record(action="sales.sale.voided", actor=manager, obj=voided,
                 after={"sale": sale.receipt_no, "total": str(total), "cashier": cashier.pk, "reason": reason[:200]})
    return voided, True
