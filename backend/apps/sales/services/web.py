"""The online shop.

Checkout prices the cart on the server (the browser's prices are never used), checks the stock at the shop's terminal location,
saves the order as ``pending_payment`` and starts a Paystack payment. The order becomes ``paid`` only when Paystack's signed message
arrives (or when we verify with Paystack ourselves) and the amount and currency match. Then the sale is posted exactly like a till
sale (stock issue, cost of sales, revenue, VAT, bank) in the name of the shop's service user. If posting fails (for example the stock
ran out) the order stays paid with the reason shown, and staff can retry. Every step is idempotent: Paystack sends the same message
more than once and the customer reloads pages.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounting.services.posting import JLine, post_entry
from apps.catalog.models import Product, Variant
from apps.core.exceptions import Conflict, NotFound, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.models import StockQuant
from apps.inventory.pricing.lookup import resolve_price
from apps.inventory.services import availability
from apps.sales.models import (
    DeliveryZone,
    PaymentEventLog,
    PostingAccounts,
    StoreSettings,
    WebOrder,
    WebOrderLine,
)
from apps.sales.services import paystack
from apps.sales.services.sales import PaymentIn, SaleLineIn, _q, record_sale, vat_rule

log = logging.getLogger(__name__)
ZERO = Decimal(0)
MAX_LINES = 50
MAX_QTY = Decimal("9999")
SETUP, MANAGE = "sales.setup.manage", "sales.web.manage"
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE = re.compile(r"^[0-9+()\- ]{6,40}$")


@dataclass(frozen=True)
class CartLine:
    variant_id: int
    quantity: Decimal


# ---- settings -------------------------------------------------------------------------------------------------------

def set_store(*, actor, company: Company, enabled: bool, terminal_id: int | None, service_user_id: int | None, delivery_income_id: int | None = None) -> StoreSettings:
    from apps.core.models import User
    from apps.sales.models import PostingAccounts, Terminal

    rbac.require_perm(actor, SETUP, company.pk)
    term = Terminal.objects.unscoped().filter(pk=terminal_id, company=company).first() if terminal_id else None
    user = User.objects.filter(pk=service_user_id).first() if service_user_id else None
    if enabled:
        if term is None or not term.is_active:
            raise ValidationFailure("Pick an active terminal to take the shop's stock from (create one called WEB under Till setup).", code="terminal_required")
        if user is None or not user.is_active:
            raise ValidationFailure("Pick the user the web sales are posted under.", code="service_user_required")
        if not rbac.has_perm(user, "sales.sale.create", company.pk, term.branch_id) or not rbac.has_perm(user, "accounting.journal.post", company.pk, term.branch_id):
            raise ValidationFailure("That user cannot post sales at the terminal's branch. Give them a sales role there first.", code="service_user_cannot_post")
        if not PostingAccounts.objects.unscoped().filter(company=company).exists():
            raise Conflict("Set the till sales accounts first; web sales post to the same accounts.", code="posting_accounts_missing")
    income = None
    if delivery_income_id:
        from apps.accounting.models import Account
        income = Account.objects.unscoped().filter(pk=delivery_income_id, company=company, type="income", is_postable=True).first()
        if income is None:
            raise ValidationFailure("The delivery income account must be a postable income account of this company.", code="bad_account")
    with transaction.atomic():
        row, _ = StoreSettings.objects.unscoped().select_for_update().get_or_create(company=company)
        before = {"enabled": row.enabled, "terminal": row.terminal_id, "service_user": row.service_user_id}
        row.enabled, row.terminal, row.service_user, row.delivery_income = enabled, term, user, income
        row.save()
        audit.record(action="sales.store.set", actor=actor, obj=row, before=before,
                     after={"enabled": enabled, "terminal": term.pk if term else None, "service_user": user.pk if user else None})
    return row


def _store(company_code: str) -> tuple[Company, StoreSettings]:
    company = Company.objects.unscoped().filter(code__iexact=(company_code or "").strip(), is_active=True).first()
    st = StoreSettings.objects.unscoped().select_related("terminal", "terminal__branch").filter(company=company).first() if company else None
    if company is None or st is None or not st.enabled or st.terminal_id is None:
        raise NotFound("This shop is not open.")
    return company, st


# ---- the catalogue --------------------------------------------------------------------------------------------------

def _available(company_id: int, location_id: int, variant_ids, branch_id: int | None = None) -> dict[int, Decimal]:
    """What the shop may promise: stock at the shop's location, less what is reserved or on hold for others."""
    rows = StockQuant.objects.unscoped().filter(company_id=company_id, location_id=location_id, variant_id__in=list(variant_ids)) \
        .values("variant_id").annotate(q=Sum("quantity"))
    out = {r["variant_id"]: r["q"] or ZERO for r in rows}
    if branch_id is not None:
        for vid in list(out):
            out[vid] = min(out[vid], availability.available(branch_id, vid))
    return out


def _price(company_id: int, branch_id: int, variant_id: int, qty: Decimal) -> Decimal | None:
    try:
        return resolve_price(company_id, variant_id, branch_id=branch_id, quantity=qty, on_date=timezone.localdate()).unit_price
    except ValidationFailure as e:
        if e.code == "no_price":
            return None
        raise


def catalogue(company_code: str) -> dict:
    """What the public shop shows: online products that have a live price, with whether they are in stock."""
    company, st = _store(company_code)
    term = st.terminal
    variants = list(Variant.objects.unscoped().select_related("product", "product__unit")
                    .filter(company=company, is_active=True, product__is_active=True, product__online=True).order_by("product__name", "sku")[:2000])
    stock = _available(company.pk, term.stock_location_id, [v.pk for v in variants], term.branch_id)
    vat_on, vat_rate = vat_rule(company.pk)
    out = []
    for v in variants:
        price = _price(company.pk, term.branch_id, v.pk, Decimal(1))
        if price is None:
            continue
        p = v.product
        avail = stock.get(v.pk, ZERO)
        unlimited = p.kind == Product.SERVICE or p.allow_negative_stock
        rate = (vat_rate if p.vat_class == "standard" else ZERO) if vat_on else ZERO
        out.append({"variant": v.pk, "sku": v.sku, "name": (p.name + (f" {v.name}" if v.name else ""))[:300], "description": p.description[:1000],
                    "unit": p.unit.name if hasattr(p.unit, "name") else "", "price": str(price), "tax_rate": str(rate),
                    "in_stock": unlimited or avail > 0, "max_quantity": None if unlimited else str(max(avail, ZERO))})
    return {"company": company.name, "currency": company.base_currency, "vat_included_in_price": False, "products": out,
            "delivery_zones": [{"id": z.pk, "name": z.name, "areas": z.areas, "fee": str(z.fee)} for z in DeliveryZone.objects.unscoped().filter(company=company, is_active=True).order_by("name")]}


def _zone(company: Company, st: StoreSettings, zone_id: int | None) -> DeliveryZone | None:
    """Delivery is by zone, with the fee the company typed. If the company has zones the customer must choose one; a fee needs an account to be booked to."""
    zones = list(DeliveryZone.objects.unscoped().filter(company=company, is_active=True))
    if zone_id is None:
        if zones:
            raise ValidationFailure("Choose where we should deliver.", code="zone_required")
        return None
    zone = next((z for z in zones if z.pk == zone_id), None)
    if zone is None:
        raise ValidationFailure("We do not deliver to that area.", code="unknown_zone")
    if zone.fee > 0 and st.delivery_income_id is None:
        raise Conflict("Delivery fees cannot be taken until the shop's delivery income account is set.", code="delivery_account_missing")
    return zone


# ---- checkout -------------------------------------------------------------------------------------------------------

def _hash(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), default=str).encode()).hexdigest()


def _clean_customer(name, phone, email, address):
    name, phone, email, address = (name or "").strip(), (phone or "").strip(), (email or "").strip().lower(), (address or "").strip()
    if not name:
        raise ValidationFailure("Your name is required.", code="name_required")
    if not PHONE.match(phone):
        raise ValidationFailure("Enter a phone number we can reach you on.", code="bad_phone")
    if not EMAIL.match(email) or len(email) > 254:
        raise ValidationFailure("Enter a valid e-mail address (Paystack sends the receipt there).", code="bad_email")
    if len(address) < 5:
        raise ValidationFailure("Enter your delivery address.", code="address_required")
    return name[:200], phone, email, address[:500]


def checkout(*, company_code: str, client_key: str, name: str, phone: str, email: str, address: str, lines: list[CartLine], zone_id: int | None = None) -> tuple[WebOrder, str, bool]:
    """Returns ``(order, payment_url, created)``. A repeated client_key with the same cart returns the same order and payment page."""
    company, st = _store(company_code)
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("client_key is required (at most 64 characters).", code="client_key_required")
    name, phone, email, address = _clean_customer(name, phone, email, address)
    if not lines:
        raise ValidationFailure("Your cart is empty.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} different items per order.", code="too_many_lines")
    merged: dict[int, Decimal] = {}
    for ln in lines:
        try:
            q = Decimal(str(ln.quantity))
        except Exception:
            raise ValidationFailure("Quantities must be numbers.", code="bad_quantity") from None
        if not q.is_finite() or q <= 0 or q > MAX_QTY or q != q.quantize(Decimal("0.0001")):
            raise ValidationFailure("Each quantity must be above zero (and a sensible size).", code="bad_quantity")
        merged[ln.variant_id] = merged.get(ln.variant_id, ZERO) + q
    h = _hash(sorted(merged.items()), name, phone, email, address, zone_id)
    ex = WebOrder.objects.unscoped().filter(company=company, client_key=key).first()
    if ex is not None:
        if ex.request_hash != h:
            raise Conflict("This checkout was already used for a different cart. Refresh and try again.", code="idempotency_conflict")
        return ex, _start_payment(ex, company), False
    if not paystack.configured():
        raise Conflict("Online payment is not available right now.", code="paystack_not_configured")
    term = st.terminal
    variants = {v.pk: v for v in Variant.objects.unscoped().select_related("product")
                .filter(pk__in=list(merged), company=company, is_active=True, product__is_active=True, product__online=True)}
    stock = _available(company.pk, term.stock_location_id, list(merged), term.branch_id)
    zone = _zone(company, st, zone_id)
    vat_on, vat_rate = vat_rule(company.pk)
    rows = []
    for vid, qty in merged.items():
        v = variants.get(vid)
        if v is None:
            raise ValidationFailure("One of the items in your cart is no longer sold online. Refresh the page.", code="unknown_item")
        p = v.product
        if not (p.kind == Product.SERVICE or p.allow_negative_stock) and stock.get(vid, ZERO) < qty:
            raise Conflict(f"Only {max(stock.get(vid, ZERO), ZERO):f} of {p.name} left in stock.", code="out_of_stock", extra={"variant": vid, "available": str(max(stock.get(vid, ZERO), ZERO))})
        price = _price(company.pk, term.branch_id, vid, qty)
        if price is None:
            raise ValidationFailure(f"{p.name} has no price right now.", code="no_price")
        rate = (vat_rate if p.vat_class == "standard" else ZERO) if vat_on else ZERO
        sub = _q(qty * price)
        rows.append((v, qty, price, rate, sub, _q(sub * rate / 100)))
    subtotal, tax = sum((r[4] for r in rows), ZERO), sum((r[5] for r in rows), ZERO)
    token_ref = None
    try:
        with transaction.atomic():
            order = WebOrder.objects.unscoped().create(
                company=company, branch=term.branch, reference=numbering.allocate(company=company, doc_type="web_order", branch=term.branch),
                client_key=key, request_hash=h, paystack_reference="pending", customer_name=name, customer_phone=phone, customer_email=email,
                delivery_address=address, subtotal=subtotal, tax_total=tax, delivery_zone=zone, delivery_fee=zone.fee if zone else ZERO,
                total=subtotal + tax + (zone.fee if zone else ZERO))
            order.paystack_reference = f"{order.reference.replace('/', '-')}-{order.public_token[:8].replace('_', 'x').replace('-', 'y')}"
            order.save(update_fields=["paystack_reference"])
            WebOrderLine.objects.unscoped().bulk_create([
                WebOrderLine(company=company, branch=term.branch, order=order, line_no=i, variant=r[0], sku=r[0].sku,
                             name=(r[0].product.name + (f" {r[0].name}" if r[0].name else ""))[:300], quantity=r[1], unit_price=r[2],
                             tax_rate=r[3], line_subtotal=r[4], line_tax=r[5]) for i, r in enumerate(rows, 1)])
            audit.record(action="sales.web_order.created", actor=None, obj=order, after={"reference": order.reference, "total": str(order.total)})
    except IntegrityError as e:
        if "uniq_weborder_client_key" in str(e) and (ex := WebOrder.objects.unscoped().filter(company=company, client_key=key).first()):
            return ex, _start_payment(ex, company), False
        raise
    del token_ref
    return order, _start_payment(order, company), True


def _callback(order: WebOrder, company: Company) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/shop/{company.code}/order/{order.paystack_reference}?token={order.public_token}"


def _start_payment(order: WebOrder, company: Company) -> str:
    """Ask Paystack for the payment page. Paystack returns the same page for the same reference, so this is safe to repeat."""
    if order.status != WebOrder.PENDING:
        raise Conflict("This order is not waiting for payment.", code="not_pending")
    data = paystack.init_transaction(email=order.customer_email, amount_kobo=paystack.to_kobo(order.total), reference=order.paystack_reference,
                                     callback_url=_callback(order, company), currency=company.base_currency)
    url = data.get("authorization_url")
    if not url:
        raise Conflict("Paystack did not give a payment page. Try again.", code="paystack_refused")
    return url


# ---- payment confirmation ---------------------------------------------------------------------------------------------

def _log(reference: str, event: str, outcome: str, note: str = ""):
    PaymentEventLog.objects.create(reference=reference[:80], event=event[:60], outcome=outcome, note=note[:300])


def confirm_payment(*, reference: str, status: str, amount_kobo: int, currency: str, event: str = "charge.success") -> str:
    """Apply a payment message (from the signed webhook or from our own verify call). Returns what happened. Never raises on a
    message that is merely odd: it is logged and left for a person."""
    order = WebOrder.objects.unscoped().select_related("company").filter(paystack_reference=reference).first()
    if order is None:
        _log(reference, event, "unknown_order")
        return "unknown_order"
    if status != "success":
        _log(reference, event, "not_success", status)
        return "not_success"
    with transaction.atomic():
        o = WebOrder.objects.unscoped().select_for_update().select_related("company").get(pk=order.pk)
        if o.status != WebOrder.PENDING:
            _log(reference, event, "already_paid" if o.status != WebOrder.CANCELLED else "paid_after_cancel", o.status)
            if o.status == WebOrder.CANCELLED:
                o.payment_issue = "Paid on Paystack after the order was cancelled. Refund the customer on Paystack."
                o.save(update_fields=["payment_issue", "updated_at"])
            return "already_paid"
        expected = paystack.to_kobo(o.total)
        if int(amount_kobo) != expected or (currency or "").upper() != o.company.base_currency.upper():
            o.payment_issue = f"Paystack reported {amount_kobo} {currency}, expected {expected} {o.company.base_currency}. Check Paystack before shipping."
            o.save(update_fields=["payment_issue", "updated_at"])
            _log(reference, event, "amount_mismatch", o.payment_issue)
            audit.record(action="sales.web_order.payment_mismatch", actor=None, obj=o, extra={"got": f"{amount_kobo} {currency}", "expected": expected})
            return "amount_mismatch"
        o.status, o.paid_at, o.payment_issue = WebOrder.PAID, timezone.now(), ""
        o.save(update_fields=["status", "paid_at", "payment_issue", "updated_at"])
        _log(reference, event, "paid")
        audit.record(action="sales.web_order.paid", actor=None, obj=o, extra={"reference": o.reference, "total": str(o.total)})
        reserved = _reserve(o)
    if reserved:
        post_order(o)
    return "paid"


def _reserve(o: WebOrder) -> bool:
    """Payment is confirmed: set the goods aside now, under the stock lock, so a till sale cannot take the same last unit. If another buyer
    got there first the order stays paid but unposted with a clear note, and a person refunds it on Paystack."""
    st = StoreSettings.objects.unscoped().select_related("terminal", "service_user").filter(company_id=o.company_id).first()
    if st is None or st.terminal_id is None or st.service_user_id is None:
        WebOrder.objects.unscoped().filter(pk=o.pk).update(posting_error="The shop's terminal and posting user are not set.")
        return False
    lines = [availability.ReserveIn(ln.variant_id, ln.quantity) for ln in WebOrderLine.objects.unscoped().filter(order=o).select_related("variant__product")
             if not (ln.variant.product.kind == Product.SERVICE or ln.variant.product.allow_negative_stock)]
    if not lines:
        return True
    try:
        with transaction.atomic():
            availability.reserve(actor=st.service_user, company=o.company, branch=st.terminal.branch, source_type="web_order", source_id=str(o.pk), lines=lines)
        return True
    except Conflict as e:
        msg = f"Paid, but the stock is gone ({e.message}). Refund the customer on Paystack."[:500]
    except Exception as e:  # noqa: BLE001
        msg = f"Paid, but the stock could not be set aside: {getattr(e, 'message', None) or e}"[:500]
    WebOrder.objects.unscoped().filter(pk=o.pk).update(payment_issue=msg, posting_error="Not posted: stock could not be reserved.")
    audit.record(action="sales.web_order.not_reserved", actor=None, obj=o, extra={"note": msg})
    return False


def post_order(order: WebOrder) -> bool:
    """Post a paid order as a sale. True when it is (now) posted. Failure is kept on the order, never raised."""
    try:
        with transaction.atomic():
            o = WebOrder.objects.unscoped().select_for_update().select_related("company", "branch").get(pk=order.pk)
            if o.sale_id is not None:
                return True
            if o.status not in (WebOrder.PAID, WebOrder.DISPATCHED, WebOrder.DELIVERED):
                raise Conflict("Only a paid order can be posted.", code="not_paid")
            st = StoreSettings.objects.unscoped().select_related("terminal", "service_user").filter(company_id=o.company_id).first()
            if st is None or st.terminal_id is None or st.service_user_id is None:
                raise Conflict("The shop's terminal and posting user are not set.", code="store_not_set_up")
            lines = [SaleLineIn(ln.variant_id, ln.quantity, ln.unit_price, ln.tax_rate) for ln in WebOrderLine.objects.unscoped().filter(order=o).order_by("line_no")]
            goods = o.subtotal + o.tax_total
            sale, _ = record_sale(actor=st.service_user, terminal=st.terminal, client_txn_id=o.paystack_reference[:64], sold_at=o.paid_at, lines=lines,
                                  payments=[PaymentIn("card", goods, o.paystack_reference)], reserved_for=("web_order", str(o.pk)))
            if sale.total != goods:
                raise Conflict(f"The posted sale total {sale.total:f} differs from the order total {goods:f}.", code="total_changed")
            if o.delivery_fee > 0:
                accts = PostingAccounts.objects.unscoped().get(company_id=o.company_id)
                post_entry(actor=st.service_user, company=o.company, branch=o.branch, entry_date=timezone.localdate(o.paid_at), source_type="web_delivery_fee",
                           source_id=str(o.pk), memo=f"{o.reference} delivery",
                           lines=[JLine(accts.bank_id, debit=o.delivery_fee, description=o.reference), JLine(st.delivery_income_id, credit=o.delivery_fee, description=o.reference)])
            o.sale, o.posting_error = sale, ""
            o.save(update_fields=["sale", "posting_error", "updated_at"])
            audit.record(action="sales.web_order.posted", actor=None, obj=o, extra={"sale": sale.pk, "receipt": sale.receipt_no})
            return True
    except Exception as e:  # noqa: BLE001 - kept on the order for staff; the payment itself already succeeded
        msg = (getattr(e, "message", None) or str(e))[:500]
        log.warning("web order %s could not be posted: %s", order.pk, msg)
        WebOrder.objects.unscoped().filter(pk=order.pk).update(posting_error=msg)
        return False


def verify_and_confirm(order: WebOrder) -> WebOrder:
    """The customer came back from Paystack: ask Paystack ourselves instead of trusting the browser, then apply it."""
    if order.status == WebOrder.PENDING and paystack.configured():
        try:
            d = paystack.verify(order.paystack_reference)
        except Conflict:
            return order  # Paystack unreachable: the signed webhook will still settle it
        confirm_payment(reference=order.paystack_reference, status=str(d.get("status", "")), amount_kobo=int(d.get("amount") or 0),
                        currency=str(d.get("currency", "")), event="verify")
        order = WebOrder.objects.unscoped().get(pk=order.pk)
    return order


# ---- staff actions ------------------------------------------------------------------------------------------------------

def retry_posting(*, actor, order: WebOrder) -> WebOrder:
    rbac.require_perm(actor, MANAGE, order.company_id, order.branch_id)
    if order.status == WebOrder.PENDING or order.status == WebOrder.CANCELLED:
        raise Conflict("Only a paid order can be posted.", code="not_paid")
    post_order(order)
    return WebOrder.objects.unscoped().get(pk=order.pk)


def _advance(actor, order: WebOrder, allowed: tuple[str, ...], to: str) -> WebOrder:
    rbac.require_perm(actor, MANAGE, order.company_id, order.branch_id)
    with transaction.atomic():
        o = WebOrder.objects.unscoped().select_for_update().get(pk=order.pk)
        if o.status not in allowed:
            raise Conflict(f"A {o.status.replace('_', ' ')} order cannot be marked {to}.", code="bad_transition")
        if o.sale_id is None:
            raise Conflict("Post this order to the books first (the stock may have run out).", code="not_posted")
        before, o.status = o.status, to
        with status_change(actor, f'web order {to}'):
            o.save(update_fields=["status", "updated_at"])
        audit.record(action=f"sales.web_order.{to}", actor=actor, obj=o, before={"status": before}, after={"status": to})
    return o


def dispatch_order(*, actor, order: WebOrder) -> WebOrder:
    return _advance(actor, order, (WebOrder.PAID,), WebOrder.DISPATCHED)


def deliver_order(*, actor, order: WebOrder) -> WebOrder:
    return _advance(actor, order, (WebOrder.DISPATCHED,), WebOrder.DELIVERED)


def cancel_unpaid(*, actor, order: WebOrder, reason: str) -> WebOrder:
    """Cancel an order the customer never paid. A paid order is refunded on Paystack and returned through the till returns screen."""
    rbac.require_perm(actor, MANAGE, order.company_id, order.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required.", code="reason_required")
    with transaction.atomic():
        o = WebOrder.objects.unscoped().select_for_update().get(pk=order.pk)
        if o.status != WebOrder.PENDING:
            raise Conflict("Only an order waiting for payment can be cancelled here. Refund a paid order on Paystack and return it at the till.", code="bad_transition")
        o.status, o.closing_note = WebOrder.CANCELLED, reason.strip()[:500]
        o.save(update_fields=["status", "closing_note", "updated_at"])
        audit.record(action="sales.web_order.cancelled", actor=actor, obj=o, before={"status": "pending_payment"}, after={"reason": reason.strip()[:500]})
    return o
