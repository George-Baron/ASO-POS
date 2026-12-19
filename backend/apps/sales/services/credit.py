"""Customer credit. Limits, terms and holds are typed by the company. A customer with no terms row is a cash customer and is not checked."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db.models import Sum

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.sales.models import CreditTerms, CustomerReceipt, SalesInvoice, SalesOrder

MANAGE = "sales.credit.manage"
ZERO = Decimal(0)


def terms_for(company_id: int, customer_id: int | None) -> CreditTerms | None:
    if customer_id is None:
        return None
    return CreditTerms.objects.unscoped().filter(company_id=company_id, customer_id=customer_id).first()


def exposure(company_id: int, customer_id: int, *, exclude_order: int | None = None) -> Decimal:
    """What the customer owes or has committed to: unpaid balance of live invoices, plus open orders not yet invoiced."""
    inv = SalesInvoice.objects.unscoped().filter(company_id=company_id, customer_id=customer_id, reversal__isnull=True)
    owed = inv.aggregate(t=Sum("total"))["t"] or ZERO
    paid = CustomerReceipt.objects.unscoped().filter(invoice__in=inv, reversal__isnull=True).aggregate(t=Sum("amount"))["t"] or ZERO
    open_orders = SalesOrder.objects.unscoped().filter(company_id=company_id, customer_id=customer_id, status="open")
    invoiced = SalesInvoice.objects.unscoped().filter(order__in=open_orders, reversal__isnull=True).values_list("order_id", flat=True)
    q = open_orders.exclude(pk__in=list(invoiced))
    if exclude_order:
        q = q.exclude(pk=exclude_order)
    return (owed - paid) + (q.aggregate(t=Sum("total"))["t"] or ZERO)


def _money(v, label):
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None
    if not d.is_finite() or d < 0 or d != d.quantize(Decimal("0.0001")):
        raise ValidationFailure(f"{label} must be zero or more, with at most 4 decimals.", code="bad_number")
    return d


def set_terms(*, actor, company: Company, customer_id: int, credit_limit, terms_days: int) -> CreditTerms:
    rbac.require_perm(actor, MANAGE, company.pk)
    limit = _money(credit_limit, "Credit limit")
    if not isinstance(terms_days, int) or isinstance(terms_days, bool) or not 0 <= terms_days <= 365:
        raise ValidationFailure("Payment terms must be 0 to 365 days.", code="bad_terms")
    row, created = CreditTerms.objects.unscoped().get_or_create(company=company, customer_id=customer_id, defaults={"credit_limit": limit, "terms_days": terms_days})
    before = None if created else {"limit": str(row.credit_limit), "terms": row.terms_days}
    if not created:
        row.credit_limit, row.terms_days = limit, terms_days
        row.save(update_fields=["credit_limit", "terms_days", "updated_at"])
    audit.record(action="sales.credit.terms_set", actor=actor, obj=row, before=before, after={"limit": str(limit), "terms": terms_days})
    return row


def hold(*, actor, company: Company, customer_id: int, reason: str) -> CreditTerms:
    rbac.require_perm(actor, MANAGE, company.pk)
    reason = (reason or "").strip()[:300]
    if not reason:
        raise ValidationFailure("A reason is required to put a customer on hold.", code="reason_required")
    row = terms_for(company.pk, customer_id)
    if row is None:
        raise Conflict("Set this customer's credit terms first.", code="no_terms")
    row.on_hold, row.hold_reason = True, reason
    row.save(update_fields=["on_hold", "hold_reason", "updated_at"])
    audit.record(action="sales.credit.hold", actor=actor, obj=row, extra={"reason": reason})
    return row


def release(*, actor, company: Company, customer_id: int) -> CreditTerms:
    rbac.require_perm(actor, MANAGE, company.pk)
    row = terms_for(company.pk, customer_id)
    if row is None:
        raise Conflict("This customer has no credit terms.", code="no_terms")
    row.on_hold, row.hold_reason = False, ""
    row.save(update_fields=["on_hold", "hold_reason", "updated_at"])
    audit.record(action="sales.credit.release", actor=actor, obj=row)
    return row
