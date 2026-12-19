"""Record a sale (the walking skeleton).

One transaction writes: the sale, its lines and payments, the stock issue (FIFO cost) and a balanced journal entry.
The sale is idempotent on ``(terminal, client_txn_id)``: a replay returns the original sale and writes nothing.
Tax rates are supplied by the till. A line may omit its price: the server then resolves it from the live price lists as of
the sale date. A price the till did send is kept (an offline sale must never be lost to a price change) but is compared
with the list price and flagged when it differs. Either way the line records the list price, the list and the source.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounting.services.posting import JLine, post_entry
from apps.catalog.models import Variant
from apps.catalog.selectors import catalogue as catalog_sel
from apps.catalog.selectors import packaging as pack_sel
from apps.core import events
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, numbering, rbac
from apps.inventory.models import StockMoveLine
from apps.inventory.pricing.lookup import resolve_price
from apps.inventory.services import allocation
from apps.inventory.services.ledger import Line, post_move
from apps.sales.models import (
    PostingAccounts,
    Sale,
    SaleLine,
    SaleLineBatch,
    SalePayment,
    SalesSettings,
    Terminal,
)
from apps.sales.models.sales import METHODS
from apps.sales.services.setup import receipt_doc_type

FOUR = Decimal("0.0001")
ZERO = Decimal(0)
SALE_RECORDED = "sales.sale_recorded"
METHOD_CODES = {m for m, _ in METHODS}
MAX_LINES = 200


@dataclass(frozen=True)
class SaleLineIn:
    variant_id: int
    quantity: Decimal
    unit_price: Decimal | None  # None: the server prices the line
    tax_rate: Decimal = ZERO  # percent, e.g. 7.5
    discount_percent: Decimal = ZERO  # off the line's price, 0-100; capped by the company's limit
    packaging_id: int | None = None  # None: sold by the base unit. Otherwise quantity and price count packs
    factor: Decimal | None = None  # the pack size the till saw; if the office changed it since, the sale is refused, not repriced


@dataclass(frozen=True)
class PaymentIn:
    method: str
    amount: Decimal
    reference: str = ""


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d != _q(d):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code=code)
    return d


def _clean(lines: list[SaleLineIn], payments: list[PaymentIn], *, points_pay: bool = False):
    if not lines:
        raise ValidationFailure("A sale needs at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per sale.", code="too_many_lines")
    out = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        q = _dec(ln.quantity, n + "quantity", "bad_quantity")
        p = None if ln.unit_price is None else _dec(ln.unit_price, n + "price", "bad_price")
        r = _dec(ln.tax_rate, n + "tax rate", "bad_tax_rate")
        if q <= 0:
            raise ValidationFailure(n + "quantity must be above zero.", code="bad_quantity")
        if p is not None and p < 0:
            raise ValidationFailure(n + "price cannot be negative.", code="bad_price")
        if not (0 <= r <= 100):
            raise ValidationFailure(n + "tax rate must be between 0 and 100.", code="bad_tax_rate")
        d = _dec(ln.discount_percent, n + "discount", "bad_discount")
        if not (0 <= d <= 100):
            raise ValidationFailure(n + "discount must be between 0 and 100 percent.", code="bad_discount")
        f = None if ln.factor is None else _dec(ln.factor, n + "pack size", "bad_factor")
        out.append((ln.variant_id, q, p, r, d, ln.packaging_id, f))
    pays = []
    for i, py in enumerate(payments or [], 1):
        n = f"Payment {i}: "
        if py.method not in METHOD_CODES:
            raise ValidationFailure(n + f"unknown method {py.method!r}.", code="bad_payment_method")
        a = _dec(py.amount, n + "amount", "bad_amount")
        if a <= 0:
            raise ValidationFailure(n + "amount must be above zero.", code="bad_amount")
        pays.append((py.method, a, (py.reference or "")[:100]))
    if not pays and not points_pay:  # a sale paid wholly in points has no money payment
        raise ValidationFailure("A sale needs at least one payment.", code="no_payments")
    return out, pays


def _price_lines(clean, terminal: Terminal, sold_at: datetime):
    """Final lines: (variant, qty, price, tax rate, net, tax, list price, price list id, source, differs, discount percent,
    packaging id, pack name, factor, base quantity). Quantity and price are per pack; stock moves in base units."""
    on_date = timezone.localdate(sold_at)
    vat_on, vat_rate = vat_rule(terminal.company_id)
    classes = dict(Variant.objects.unscoped().filter(pk__in={c[0] for c in clean}).values_list("pk", "product__vat_class")) if vat_on else {}
    out = []
    for i, (variant_id, q, till_price, r, disc, pack_id, seen_factor) in enumerate(clean, 1):
        if vat_on:  # the office decides the rate, never the till
            r = vat_rate if classes.get(variant_id, "standard") == "standard" else ZERO
        pack = pack_sel.get_pack(terminal.company_id, variant_id, pack_id, usage="sales")
        if seen_factor is not None and seen_factor != pack.factor:
            raise Conflict(f"Line {i}: the pack size of {pack.name} changed from {seen_factor:f} to {pack.factor:f} since the till "
                           "loaded it. Check the line and sell it again.", code="packaging_factor_changed",
                           extra={"line": i, "packaging_id": pack_id, "till_factor": str(seen_factor), "factor": str(pack.factor)})
        base_qty = pack_sel.to_base(q, pack.factor, allow_fraction=pack.allows_fraction)
        found = None
        try:
            found = resolve_price(terminal.company_id, variant_id, branch_id=terminal.branch_id, quantity=q, on_date=on_date,
                                  packaging_id=pack_id)
        except ValidationFailure as e:
            if e.code != "no_price":
                raise
            if till_price is None:
                raise ValidationFailure(f"Line {i}: no live price list prices this product, so it cannot be sold without a price.",
                                        code="no_price") from None
        list_price = found.unit_price if found else None
        price = list_price if till_price is None else till_price
        differs = list_price is not None and price != list_price
        source = "list" if till_price is None or (list_price is not None and not differs) else "till"
        net = _q(q * price * (100 - disc) / 100)
        out.append((variant_id, q, price, r, net, _q(net * r / 100), list_price, found.price_list_id if found else None, source, differs, disc,
                    pack_id, pack.name, pack.factor, base_qty))
    return out


def max_discount_percent(company_id: int) -> Decimal:
    """The most a cashier may take off a line. Nothing configured means no discounts at all."""
    row = SalesSettings.objects.unscoped().filter(company_id=company_id).first()
    return row.max_discount_percent if row else ZERO


def vat_rule(company_id: int) -> tuple[bool, Decimal]:
    """(switched on, rate in percent). Nothing configured means VAT is off."""
    row = SalesSettings.objects.unscoped().filter(company_id=company_id).first()
    return (bool(row and row.vat_enabled), row.vat_rate if row else Decimal("7.5"))


def _hash(terminal_id, sold_at, lines, pays, redeem_points: int = 0) -> str:
    payload = [terminal_id, sold_at.isoformat(), [[v, str(q), None if p is None else str(p), str(r), str(d)] + ([pk, str(f)] if pk is not None else [])
                for v, q, p, r, d, pk, f in lines],
               [[m, str(a), ref] for m, a, ref in pays]] + ([redeem_points] if redeem_points else [])
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def _existing(terminal_id, txn, h) -> Sale | None:
    ex = Sale.objects.unscoped().filter(terminal_id=terminal_id, client_txn_id=txn).first()
    if ex is not None and ex.request_hash != h:
        raise Conflict("This transaction id was already used for a different sale.", code="idempotency_mismatch")
    return ex


POINTS_REDEEMED = "sales.points_redeemed"  # event name as a string: sales never imports customers


def _redemption_value(terminal: Terminal, accts: PostingAccounts, sold_at: datetime, customer_id, points: int) -> Decimal:
    """What the points are worth in money, after every rule has passed. All rules are the company's own; none is built in."""
    if not points:
        return ZERO
    rule = SalesSettings.objects.unscoped().filter(company_id=terminal.company_id).first()
    per = rule.loyalty_value_per_point if rule else ZERO
    if per <= 0:
        raise ValidationFailure("Points cannot be redeemed: the company has not set what a point is worth.", code="redemption_not_enabled")
    if not customer_id:
        raise ValidationFailure("Choose the customer whose points are being redeemed.", code="customer_required")
    if accts.loyalty_liability_id is None:
        raise Conflict("Set the loyalty liability account before points can be redeemed.", code="loyalty_account_missing")
    day = timezone.localdate(sold_at)
    used = sum(Sale.objects.unscoped().filter(terminal=terminal, redeemed_points__gt=0).filter(
        sold_at__date=day).values_list("redeemed_points", flat=True))
    cap = rule.loyalty_offline_daily_cap
    if used + points > cap:
        raise Conflict(f"This till may redeem {cap} points a day and has used {used}. The company can raise the cap.",
                       code="redemption_cap_exceeded", extra={"cap": cap, "used": used, "asked": points})
    return _q(per * points)


def record_sale(*, actor, terminal: Terminal, client_txn_id: str, sold_at: datetime, lines: list[SaleLineIn],
                payments: list[PaymentIn], customer_id: int | None = None, redeem_points: int = 0, sales_rep=None,
                reserved_for: tuple[str, str] | None = None) -> tuple[Sale, bool]:
    """Returns ``(sale, created)``; ``created`` is False when this exact sale had already been recorded."""
    txn = (client_txn_id or "").strip()
    if not txn or len(txn) > 64:
        raise ValidationFailure("client_txn_id is required (at most 64 characters).", code="txn_required")
    if sold_at is None or timezone.is_naive(sold_at):
        raise ValidationFailure("sold_at must include a time zone.", code="bad_sold_at")
    rbac.require_perm(actor, "sales.sale.create", terminal.company_id, terminal.branch_id)
    clean, pays = _clean(lines, payments, points_pay=bool(redeem_points))
    if isinstance(redeem_points, bool) or not isinstance(redeem_points, int) or redeem_points < 0:
        raise ValidationFailure("Points to redeem must be a whole number, zero or more.", code="bad_points")
    h = _hash(terminal.pk, sold_at, clean, pays, redeem_points)
    if (ex := _existing(terminal.pk, txn, h)) is not None:
        return ex, False
    try:
        with transaction.atomic():
            return _record(actor, terminal, txn, sold_at, h, clean, pays, customer_id, redeem_points, sales_rep, reserved_for), True
    except IntegrityError as e:
        if "uniq_sale_per_terminal_txn" in str(e) and (ex := _existing(terminal.pk, txn, h)):
            return ex, False  # a concurrent identical request won the race
        raise


def _record(actor, terminal, txn, sold_at, h, clean, pays, customer_id=None, redeem_points=0, sales_rep=None, reserved_for=None) -> Sale:
    if not terminal.is_active:
        raise Conflict("This terminal is switched off.", code="terminal_inactive")
    limit = max_discount_percent(terminal.company_id)
    for i, c in enumerate(clean, 1):
        if c[4] > limit:
            raise ValidationFailure(f"Line {i}: a {c[4]:f}% discount is more than this company allows ({limit:f}%).",
                                    code="discount_too_high", extra={"line": i, "limit": str(limit)})
    clean = _price_lines(clean, terminal, sold_at)
    company = Company.objects.unscoped().get(pk=terminal.company_id)
    branch = terminal.branch
    accts = PostingAccounts.objects.unscoped().filter(company=company).first()
    if accts is None:
        raise Conflict("Sales cannot be posted until the sales accounts are set up.", code="posting_accounts_missing")
    subtotal = sum((c[4] for c in clean), ZERO)
    tax = sum((c[5] for c in clean), ZERO)
    total = subtotal + tax
    if total <= 0:
        raise ValidationFailure("The sale total must be above zero.", code="bad_total")
    points_value = _redemption_value(terminal, accts, sold_at, customer_id, redeem_points)
    paid = sum((p[1] for p in pays), ZERO)
    if paid + points_value != total:
        raise ValidationFailure(f"Payments ({paid + points_value:f}) must equal the sale total ({total:f}).", code="payment_mismatch",
                                extra={"total": str(total), "paid": str(paid + points_value)})

    receipt = numbering.allocate(company=company, doc_type=receipt_doc_type(terminal), branch=branch)
    sale = Sale.objects.unscoped().create(
        company=company, branch=branch, terminal=terminal, client_txn_id=txn, receipt_no=receipt, sold_at=sold_at,
        request_hash=h, cashier=actor, sales_rep=sales_rep, customer_id=customer_id, redeemed_points=redeem_points, currency=company.base_currency, subtotal=subtotal, tax_total=tax, total=total)

    # Batch-tracked lines are filled first-expiry-first-out from this till's own stock; expired and held stock is never chosen.
    rules = catalog_sel.stock_rules([c[0] for c in clean])
    move_lines, owner = [], []
    for idx, c in enumerate(clean):
        if rules[c[0]].track_batches:
            picks, short, _method = allocation.plan(branch_id=branch.pk, variant_id=c[0], quantity=c[14], today=timezone.localdate(sold_at), location_id=terminal.stock_location_id)
            if short > 0:
                raise Conflict(f"Not enough sellable stock of this batch-tracked item at this till ({c[14] - short:f} available, {c[14]:f} needed). Expired or held stock cannot be sold.",
                               code="insufficient_stock", extra={"variant": c[0], "short": f"{short:f}"})
            for pk in picks:
                move_lines.append(Line(variant_id=c[0], quantity=pk.quantity, from_location_id=terminal.stock_location_id, batch_id=pk.batch_id))
                owner.append((idx, pk))
        else:
            move_lines.append(Line(variant_id=c[0], quantity=c[14], from_location_id=terminal.stock_location_id))
            owner.append((idx, None))
    move = post_move(actor=actor, company=company, branch=branch, move_type="issue", source_type="sale",
                     source_id=str(sale.pk), posted_at=sold_at, memo=receipt, lines=move_lines,
                     reserved_for=reserved_for)
    move_costs = {ml.line_no: ml.cost_amount for ml in StockMoveLine.objects.unscoped().filter(move=move)}
    costs: dict[int, Decimal] = {}
    for n, (idx, _pk) in enumerate(owner, 1):
        costs[idx + 1] = costs.get(idx + 1, ZERO) + move_costs.get(n, ZERO)
    cost_total = ZERO
    sale_lines = []
    for i, (variant_id, q, p, r, net, tx, list_price, price_list_id, source, differs, disc, pack_id, pack_name, factor, base_qty) in enumerate(clean, 1):
        cost = costs.get(i, ZERO)
        cost_total += cost
        sale_lines.append(SaleLine(sale=sale, line_no=i, variant_id=variant_id, quantity=q, unit_price=p, tax_rate=r,
                                   net_amount=net, tax_amount=tx, cost_amount=cost, list_price=list_price,
                                   price_list_id=price_list_id, price_source=source, price_differs=differs, discount_percent=disc,
                                   packaging_id=pack_id, packaging_name=pack_name, factor=factor, base_quantity=base_qty))
    SaleLine.objects.unscoped().bulk_create(sale_lines)
    SaleLineBatch.objects.unscoped().bulk_create([SaleLineBatch(sale_line=sale_lines[idx], batch_id=pk.batch_id, batch_number=pk.batch_number, expiry_on=pk.expiry_on, quantity=pk.quantity)
                                                   for idx, pk in owner if pk is not None])
    SalePayment.objects.unscoped().bulk_create(
        [SalePayment(sale=sale, method=m, amount=a, reference=ref) for m, a, ref in pays]
        + ([SalePayment(sale=sale, method="points", amount=points_value, reference=f"{redeem_points} points")] if redeem_points else []))
    if redeem_points:
        # the points leave the customer's balance in this same transaction; too few points refuses the whole sale
        events.emit(POINTS_REDEEMED, {"sale_id": sale.pk, "company_id": company.pk, "customer_id": customer_id, "points": redeem_points,
                                      "cashier_id": actor.pk, "receipt_no": receipt})

    cash = sum((p[1] for p in pays if p[0] == "cash"), ZERO)
    bank = paid - cash
    jl = []
    for acct, amt in ((accts.cash_id, cash), (accts.bank_id, bank), (accts.loyalty_liability_id, points_value)):
        if amt > 0:
            jl.append(JLine(acct, debit=amt, description=receipt))
    if subtotal > 0:
        jl.append(JLine(accts.revenue_id, credit=subtotal, description=receipt))
    if tax > 0:
        jl.append(JLine(accts.vat_payable_id, credit=tax, description=receipt))
    if cost_total > 0:
        jl += [JLine(accts.cogs_id, debit=cost_total, description=receipt),
               JLine(accts.inventory_id, credit=cost_total, description=receipt)]
    post_entry(actor=actor, company=company, branch=branch, entry_date=timezone.localdate(sold_at),
               source_type="sale", source_id=str(sale.pk), lines=jl, memo=receipt)
    audit.record(action="sales.sale.recorded", actor=actor, obj=sale,
                 after={"receipt_no": receipt, "terminal": terminal.code, "total": str(total), "lines": len(clean),
                        "price_differs_lines": sum(1 for c in clean if c[9])})
    events.emit(SALE_RECORDED, {"sale_id": sale.pk, "company_id": company.pk, "branch_id": branch.pk,
                                "terminal_id": terminal.pk, "total": str(total), "customer_id": customer_id,
                                "cashier_id": actor.pk, "sold_at": sold_at.isoformat(), "receipt_no": receipt})
    return sale
