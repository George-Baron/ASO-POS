"""Quotations and customer orders.

Paper documents only: they price and track a deal. They reserve no stock and post nothing; the till sale still does that.
A quotation is editable while it is a draft. Its life: draft -> sent -> accepted -> ordered (or declined). "Expired" is worked
out from ``valid_until`` and never stored; an expired quotation cannot be accepted. Converting an accepted quotation to an order
is idempotent: asking twice returns the same order. Prices come from the live price lists unless the writer types one; VAT follows
the company's rule (per-product class); a discount above the company's limit is refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.catalog.models import Variant
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import approvals, audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.pricing.lookup import resolve_price
from apps.sales.models import Quotation, QuotationLine, SalesOrder, SalesOrderLine
from apps.sales.services import credit
from apps.sales.services.sales import max_discount_percent, vat_rule

FOUR = Decimal("0.0001")
ZERO = Decimal(0)
MAX_LINES = 200
QUOTE_VIEW, QUOTE_MANAGE = "sales.quote.view", "sales.quote.manage"
ORDER_VIEW, ORDER_MANAGE = "sales.order.view", "sales.order.manage"


@dataclass(frozen=True)
class DocLineIn:
    variant_id: int
    quantity: Decimal
    unit_price: Decimal | None = None  # None: the live price list decides
    discount_percent: Decimal = ZERO


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def _dec(value, label: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None
    if not d.is_finite() or d != _q(d):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code="bad_number")
    return d


def is_expired(q: Quotation, today: date | None = None) -> bool:
    return q.status in ("draft", "sent") and q.valid_until < (today or timezone.localdate())


def shown_status(q: Quotation, today: date | None = None) -> str:
    return "expired" if is_expired(q, today) else q.status


def _price(company: Company, branch: Branch, lines: list[DocLineIn], on_date: date, actor=None, over: list[int] | None = None):
    """Rows ready to store: (variant, sku, name, qty, price, discount, rate, subtotal, tax)."""
    if not lines:
        raise ValidationFailure("Add at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines.", code="too_many_lines")
    limit = max_discount_percent(company.pk)
    vat_on, vat_rate = vat_rule(company.pk)
    ids = {ln.variant_id for ln in lines}
    variants = {v.pk: v for v in Variant.objects.unscoped().select_related("product").filter(pk__in=ids, company_id=company.pk)}
    out = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        v = variants.get(ln.variant_id)
        if v is None:
            raise ValidationFailure(n + "unknown product.", code="unknown_variant")
        qty = _dec(ln.quantity, n + "quantity")
        if qty <= 0:
            raise ValidationFailure(n + "quantity must be above zero.", code="bad_quantity")
        disc = _dec(ln.discount_percent, n + "discount")
        if disc < 0 or disc > 100:
            raise ValidationFailure(n + "discount must be between 0 and 100.", code="bad_discount")
        if disc > limit and over is not None:
            over.append(i)  # an order may go on, but it waits for approval
        elif disc > limit:
            raise ValidationFailure(f"{n}a {disc:f}% discount is more than this company allows ({limit:f}%).",
                                    code="discount_too_high", extra={"line": i, "limit": str(limit)})
        if ln.unit_price is None:
            try:
                price = resolve_price(company.pk, v.pk, branch_id=branch.pk, quantity=qty, on_date=on_date).unit_price
            except ValidationFailure as e:
                if e.code != "no_price":
                    raise
                raise ValidationFailure(n + "no live price list prices this product. Type a price.", code="no_price") from None
        else:
            price = _dec(ln.unit_price, n + "price")
            if price < 0:
                raise ValidationFailure(n + "price cannot be negative.", code="bad_price")
            listed = None
            try:
                listed = resolve_price(company.pk, v.pk, branch_id=branch.pk, quantity=qty, on_date=on_date).unit_price
            except ValidationFailure as e:
                if e.code != "no_price":
                    raise
            if listed != price and not (actor is not None and rbac.has_perm(actor, "sales.price.override", company.pk, branch.pk)):
                raise ValidationFailure(n + "this price is not from a price list. You need permission to type a different price.", code="price_override_not_allowed")
        rate = (vat_rate if v.product.vat_class == "standard" else ZERO) if vat_on else ZERO
        sub = _q(qty * price * (100 - disc) / 100)
        out.append((v, qty, price, disc, rate, sub, _q(sub * rate / 100)))
    return out


def _totals(rows):
    sub = sum((r[5] for r in rows), ZERO)
    tax = sum((r[6] for r in rows), ZERO)
    return sub, tax, sub + tax


def _line_kwargs(company_id, branch_id, i, r):
    v, qty, price, disc, rate, sub, tax = r
    return dict(company_id=company_id, branch_id=branch_id, line_no=i, variant=v, sku=v.sku, name=(v.product.name + (f" {v.name}" if v.name else ""))[:300],
                quantity=qty, unit_price=price, discount_percent=disc, tax_rate=rate, line_subtotal=sub, line_tax=tax)


def _check_scope(company: Company, branch: Branch):
    if branch.company_id != company.pk:
        raise ValidationFailure("The branch must belong to the company.", code="company_mismatch")


def _name(customer_name: str) -> str:
    n = (customer_name or "").strip()
    if not n:
        raise ValidationFailure("A customer name is required.", code="customer_required")
    return n[:200]


def _key(client_key: str) -> str:
    k = (client_key or "").strip()
    if not k or len(k) > 64:
        raise ValidationFailure("client_key is required (at most 64 characters).", code="key_required")
    return k


# ---- quotations -------------------------------------------------------------------------------------------------------

def create_quotation(*, actor, company: Company, branch: Branch, client_key: str, customer_name: str, valid_until: date,
                     lines: list[DocLineIn], customer_id: int | None = None, customer_phone: str = "", memo: str = "") -> tuple[Quotation, bool]:
    rbac.require_perm(actor, QUOTE_MANAGE, company.pk, branch.pk)
    _check_scope(company, branch)
    key = _key(client_key)
    if (ex := Quotation.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        return ex, False
    today = timezone.localdate()
    if valid_until < today:
        raise ValidationFailure("The quotation cannot already be out of date.", code="bad_valid_until")
    rows = _price(company, branch, lines, today, actor=actor)
    sub, tax, total = _totals(rows)
    try:
        with transaction.atomic():
            q = Quotation.objects.unscoped().create(
                company=company, branch=branch, reference=numbering.allocate(company=company, doc_type="quotation", branch=branch),
                customer_id=customer_id, customer_name=_name(customer_name), customer_phone=(customer_phone or "").strip()[:40],
                memo=(memo or "").strip()[:500], subtotal=sub, tax_total=tax, total=total, created_by=actor, valid_until=valid_until, client_key=key)
            QuotationLine.objects.unscoped().bulk_create([QuotationLine(quotation=q, **_line_kwargs(company.pk, branch.pk, i, r)) for i, r in enumerate(rows, 1)])
            audit.record(action="sales.quotation.created", actor=actor, obj=q, after={"reference": q.reference, "total": str(total), "lines": len(rows)})
    except IntegrityError as e:
        if "uniq_quote_client_key" in str(e) and (ex := Quotation.objects.unscoped().filter(company=company, client_key=key).first()):
            return ex, False
        raise
    return q, True


def update_quotation(*, actor, quotation: Quotation, customer_name: str, valid_until: date, lines: list[DocLineIn],
                     customer_id: int | None = None, customer_phone: str = "", memo: str = "") -> Quotation:
    rbac.require_perm(actor, QUOTE_MANAGE, quotation.company_id, quotation.branch_id)
    with transaction.atomic():
        q = Quotation.objects.unscoped().select_for_update().get(pk=quotation.pk)
        if q.status != "draft":
            raise Conflict("Only a draft quotation can be edited.", code="not_draft")
        if valid_until < timezone.localdate():
            raise ValidationFailure("The quotation cannot already be out of date.", code="bad_valid_until")
        rows = _price(q.company, q.branch, lines, timezone.localdate(), actor=actor)
        q.subtotal, q.tax_total, q.total = _totals(rows)
        q.customer_id, q.customer_name, q.customer_phone = customer_id, _name(customer_name), (customer_phone or "").strip()[:40]
        q.memo, q.valid_until = (memo or "").strip()[:500], valid_until
        q.save()
        QuotationLine.objects.unscoped().filter(quotation=q).delete()
        QuotationLine.objects.unscoped().bulk_create([QuotationLine(quotation=q, **_line_kwargs(q.company_id, q.branch_id, i, r)) for i, r in enumerate(rows, 1)])
        audit.record(action="sales.quotation.updated", actor=actor, obj=q, after={"total": str(q.total), "lines": len(rows)})
    return q


def _move(actor, quotation: Quotation, allowed: tuple[str, ...], to: str, *, reason: str = "", needs_valid: bool = False) -> Quotation:
    rbac.require_perm(actor, QUOTE_MANAGE, quotation.company_id, quotation.branch_id)
    with transaction.atomic():
        q = Quotation.objects.unscoped().select_for_update().get(pk=quotation.pk)
        if q.status not in allowed:
            raise Conflict(f"A {q.status} quotation cannot be made {to}.", code="bad_transition")
        if needs_valid and is_expired(q):
            raise Conflict("This quotation has expired. Write a new one.", code="expired")
        before = q.status
        q.status = to
        if reason:
            q.decline_reason = reason
        with status_change(actor, reason or f'quotation {to}'):
            q.save(update_fields=["status", "decline_reason", "updated_at"])
        audit.record(action=f"sales.quotation.{to}", actor=actor, obj=q, before={"status": before}, after={"status": to, "reason": reason})
    return q


def send_quotation(*, actor, quotation: Quotation) -> Quotation:
    return _move(actor, quotation, ("draft",), "sent", needs_valid=True)


def accept_quotation(*, actor, quotation: Quotation) -> Quotation:
    return _move(actor, quotation, ("sent",), "accepted", needs_valid=True)


def decline_quotation(*, actor, quotation: Quotation, reason: str) -> Quotation:
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("A reason is required.", code="reason_required")
    return _move(actor, quotation, ("draft", "sent"), "declined", reason=reason[:500])


# ---- orders -----------------------------------------------------------------------------------------------------------

def convert_to_order(*, actor, quotation: Quotation, promised_date: date | None = None) -> tuple[SalesOrder, bool]:
    """Accepted quotation -> open order with the same lines and prices. Idempotent: a second call returns the same order."""
    rbac.require_perm(actor, ORDER_MANAGE, quotation.company_id, quotation.branch_id)
    with transaction.atomic():
        q = Quotation.objects.unscoped().select_for_update().select_related("company", "branch").get(pk=quotation.pk)
        if (ex := SalesOrder.objects.unscoped().filter(quotation=q).first()) is not None:
            return ex, False
        if q.status != "accepted":
            raise Conflict("Only an accepted quotation can become an order.", code="not_accepted")
        o = SalesOrder.objects.unscoped().create(
            company=q.company, branch=q.branch, reference=numbering.allocate(company=q.company, doc_type="sales_order", branch=q.branch),
            customer_id=q.customer_id, customer_name=q.customer_name, customer_phone=q.customer_phone, memo=q.memo, subtotal=q.subtotal,
            tax_total=q.tax_total, total=q.total, created_by=actor, quotation=q, order_date=timezone.localdate(), promised_date=promised_date,
            client_key=f"quote-{q.pk}")
        SalesOrderLine.objects.unscoped().bulk_create([
            SalesOrderLine(order=o, company_id=ln.company_id, branch_id=ln.branch_id, line_no=ln.line_no, variant_id=ln.variant_id, sku=ln.sku, name=ln.name,
                           quantity=ln.quantity, unit_price=ln.unit_price, discount_percent=ln.discount_percent, tax_rate=ln.tax_rate,
                           line_subtotal=ln.line_subtotal, line_tax=ln.line_tax)
            for ln in QuotationLine.objects.unscoped().filter(quotation=q)])
        q.status = "ordered"
        with status_change(actor, 'converted to order'):
            q.save(update_fields=["status", "updated_at"])
        audit.record(action="sales.order.created", actor=actor, obj=o, after={"reference": o.reference, "from_quotation": q.reference, "total": str(o.total)})
        o = review_order(actor, o, [])
    return o, True


def create_order(*, actor, company: Company, branch: Branch, client_key: str, customer_name: str, lines: list[DocLineIn],
                 order_date: date | None = None, promised_date: date | None = None, customer_id: int | None = None,
                 customer_phone: str = "", memo: str = "", sales_rep=None) -> tuple[SalesOrder, bool]:
    """An order taken directly, with no quotation first."""
    rbac.require_perm(actor, ORDER_MANAGE, company.pk, branch.pk)
    _check_scope(company, branch)
    key = _key(client_key)
    if (ex := SalesOrder.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        return ex, False
    day = order_date or timezone.localdate()
    if promised_date and promised_date < day:
        raise ValidationFailure("The promised date cannot be before the order date.", code="bad_promised_date")
    over: list[int] = []
    rows = _price(company, branch, lines, day, actor=actor, over=over)
    sub, tax, total = _totals(rows)
    try:
        with transaction.atomic():
            o = SalesOrder.objects.unscoped().create(
                company=company, branch=branch, reference=numbering.allocate(company=company, doc_type="sales_order", branch=branch),
                customer_id=customer_id, customer_name=_name(customer_name), customer_phone=(customer_phone or "").strip()[:40],
                memo=(memo or "").strip()[:500], subtotal=sub, tax_total=tax, total=total, created_by=actor, order_date=day,
                promised_date=promised_date, client_key=key, sales_rep=_rep(company, sales_rep))
            SalesOrderLine.objects.unscoped().bulk_create([SalesOrderLine(order=o, **_line_kwargs(company.pk, branch.pk, i, r)) for i, r in enumerate(rows, 1)])
            audit.record(action="sales.order.created", actor=actor, obj=o, after={"reference": o.reference, "total": str(total), "lines": len(rows)})
            o = review_order(actor, o, over)
    except IntegrityError as e:
        if "uniq_order_client_key" in str(e) and (ex := SalesOrder.objects.unscoped().filter(company=company, client_key=key).first()):
            return ex, False
        raise
    return o, True


def _rep(company: Company, user):
    if user is None:
        return None
    from apps.sales.models import SalesRep
    if not SalesRep.objects.unscoped().filter(company=company, user=user, is_active=True).exists():
        raise ValidationFailure("That person is not an active sales rep.", code="not_a_rep")
    return user


def review_order(actor, o: SalesOrder, over: list[int]) -> SalesOrder:
    """Credit and discount checks on a new order. An order beyond the customer's limit, or with a discount above the company's limit, waits
    for approval; a customer on hold gets no order at all. No approval rule for it means the order is refused (fail closed)."""
    reasons: list[str] = []
    terms = credit.terms_for(o.company_id, o.customer_id)
    if terms is not None:
        if terms.on_hold:
            raise Conflict(f"This customer is on hold: {terms.hold_reason}", code="customer_on_hold")
        if credit.exposure(o.company_id, o.customer_id, exclude_order=o.pk) + o.total > terms.credit_limit:
            reasons.append("credit_limit")
    if over:
        reasons.append("discount")
    if not reasons:
        return o
    o.status, o.hold_reasons = "awaiting_approval", ",".join(reasons)
    with status_change(actor, "waiting for approval: " + ", ".join(reasons)):
        o.save(update_fields=["status", "hold_reasons", "updated_at"])
    approvals.submit(actor=actor, company=o.company, branch=o.branch, doc_type="sales_order", doc_id=str(o.pk), amount=o.total,
                     summary=f"{o.reference} {o.customer_name}: {', '.join(reasons)}")
    o.refresh_from_db()  # an auto-approval has already opened it
    return o


def on_approval(payload: dict, approved: bool) -> None:
    """Approval outcome for an order that was waiting."""
    if payload.get("doc_type") != "sales_order":
        return
    o = SalesOrder.objects.unscoped().select_for_update().filter(pk=payload.get("doc_id")).first()
    if o is None or o.status != "awaiting_approval":
        return
    actor = None
    if payload.get("actor_id"):
        from apps.core.models import User
        actor = User.objects.filter(pk=payload["actor_id"]).first()
    o.status = "open" if approved else "cancelled"
    if not approved:
        o.closing_note = "Not approved."
    with status_change(actor, "approved" if approved else "not approved"):
        o.save(update_fields=["status", "closing_note", "updated_at"])


def _close(actor, order: SalesOrder, to: str, note: str) -> SalesOrder:
    rbac.require_perm(actor, ORDER_MANAGE, order.company_id, order.branch_id)
    note = (note or "").strip()
    if to == "cancelled" and not note:
        raise ValidationFailure("A reason is required to cancel.", code="reason_required")
    with transaction.atomic():
        o = SalesOrder.objects.unscoped().select_for_update().get(pk=order.pk)
        if o.status != "open":
            raise Conflict(f"A {o.status} order cannot be changed.", code="bad_transition")
        o.status, o.closing_note = to, note[:500]
        o.save(update_fields=["status", "closing_note", "updated_at"])
        audit.record(action=f"sales.order.{to}", actor=actor, obj=o, before={"status": "open"}, after={"status": to, "note": note})
    return o


def fulfil_order(*, actor, order: SalesOrder, note: str = "") -> SalesOrder:
    return _close(actor, order, "fulfilled", note)


def cancel_order(*, actor, order: SalesOrder, reason: str) -> SalesOrder:
    return _close(actor, order, "cancelled", reason)
