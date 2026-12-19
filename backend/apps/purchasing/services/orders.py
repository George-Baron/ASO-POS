"""Purchase orders: a draft is sent for approval (fail-closed) and, once approved, is open for receiving. Receiving never
changes the order's status; a person closes the order when nothing more is expected, or cancels it before anything arrives."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from apps.catalog.selectors import catalogue as catalog_sel
from apps.catalog.selectors import packaging as pack_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac, workflow
from apps.purchasing.models import PurchaseOrder, PurchaseOrderLine, Supplier

CREATE, VIEW = "purchasing.order.create", "purchasing.order.view"
FOUR = Decimal("0.0001")
MAX_LINES = 500


@dataclass(frozen=True)
class OrderLineIn:
    variant_id: int
    quantity: Decimal  # in packs when packaging_id is set, otherwise base units
    unit_cost: Decimal  # per pack when packaging_id is set, otherwise per base unit
    packaging_id: int | None = None
    # filled in by _clean (callers leave these alone): what was typed, kept beside the base-unit figures
    packaging_name: str = ""
    factor: Decimal = Decimal(1)
    pack_quantity: Decimal | None = None
    pack_unit_cost: Decimal | None = None


def to_base_line(company_id: int, variant_id: int, packaging_id: int | None, quantity: Decimal, unit_cost: Decimal, n: str = ""):
    """(base quantity, cost per base unit, PackInfo). Cost per base unit = pack cost / factor, to 4 decimals."""
    pack = pack_sel.get_pack(company_id, variant_id, packaging_id, usage="purchase")
    base_q = pack_sel.to_base(quantity, pack.factor, allow_fraction=pack.allows_fraction)
    return base_q, (unit_cost / pack.factor).quantize(FOUR, rounding=ROUND_HALF_UP), pack


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code=code)
    return d


def _clean(company: Company, lines: list[OrderLineIn]) -> list[OrderLineIn]:
    if not lines:
        raise ValidationFailure("An order needs at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per order.", code="too_many_lines")
    rules = catalog_sel.stock_rules({ln.variant_id for ln in lines})
    out = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        q = _dec(ln.quantity, n + "quantity", "bad_quantity")
        if q <= 0:
            raise ValidationFailure(n + "quantity must be greater than zero.", code="bad_quantity")
        c = _dec(ln.unit_cost, n + "unit cost", "bad_unit_cost")
        if c < 0:
            raise ValidationFailure(n + "unit cost cannot be negative.", code="bad_unit_cost")
        r = rules.get(ln.variant_id)
        if r is None or r.company_id != company.pk:
            raise ValidationFailure(n + "unknown product variant.", code="unknown_variant")
        if not r.is_goods:
            raise ValidationFailure(n + "services are not stocked and cannot be ordered here.", code="not_goods")
        if not r.is_active:
            raise ValidationFailure(n + "this product is inactive.", code="variant_inactive")
        if ln.packaging_id is None:
            out.append(OrderLineIn(ln.variant_id, q, c))
            continue
        base_q, base_c, pack = to_base_line(company.pk, ln.variant_id, ln.packaging_id, q, c)
        out.append(OrderLineIn(ln.variant_id, base_q, base_c, ln.packaging_id, pack.name, pack.factor, q, c))
    return out


def create_order(*, actor, company: Company, branch: Branch, supplier: Supplier, order_date: date, expected_date: date | None = None,
                 memo: str = "", lines: list[OrderLineIn]) -> PurchaseOrder:
    rbac.require_perm(actor, CREATE, company.pk, branch.pk)
    if branch.company_id != company.pk or supplier.company_id != company.pk:
        raise ValidationFailure("Branch and supplier must belong to the company.", code="company_mismatch")
    if not supplier.is_active:
        raise ValidationFailure("This supplier is inactive.", code="supplier_inactive")
    lines = _clean(company, lines)
    total = sum(((ln.pack_quantity * ln.pack_unit_cost) if ln.pack_quantity is not None else ln.quantity * ln.unit_cost for ln in lines),
                Decimal(0)).quantize(FOUR, rounding=ROUND_HALF_UP)
    with transaction.atomic():
        po = PurchaseOrder.objects.unscoped().create(
            company=company, branch=branch, supplier=supplier, order_date=order_date, expected_date=expected_date,
            memo=(memo or "").strip()[:500], total_value=total, created_by=actor,
            reference=numbering.allocate(company=company, doc_type="purchase_order", branch=branch))
        PurchaseOrderLine.objects.unscoped().bulk_create([
            PurchaseOrderLine(order=po, line_no=i, variant_id=ln.variant_id, quantity=ln.quantity, unit_cost=ln.unit_cost,
                              packaging_id=ln.packaging_id, packaging_name=ln.packaging_name, factor=ln.factor,
                              pack_quantity=ln.pack_quantity, pack_unit_cost=ln.pack_unit_cost)
            for i, ln in enumerate(lines, 1)])
        audit.record(action="purchasing.order.created", actor=actor, obj=po,
                     after={"reference": po.reference, "supplier": supplier.code, "lines": len(lines), "total": str(total)})
    return po


def submit_order(*, actor, order: PurchaseOrder):
    """Send for approval. Fails closed with ``no_approval_policy`` when no policy covers the value."""
    rbac.require_perm(actor, CREATE, order.company_id, order.branch_id)
    return workflow.request_approval(order, actor=actor, amount=order.total_value,
                                     summary=f"Purchase order {order.reference} for {order.supplier.name}")


def cancel_order(*, actor, order: PurchaseOrder, reason: str) -> None:
    rbac.require_perm(actor, CREATE, order.company_id, order.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to cancel.", code="reason_required")
    if PurchaseOrderLine.objects.unscoped().filter(order=order, received_quantity__gt=0).exists():
        raise Conflict("Goods have already been received against this order. Close it instead.", code="already_received")
    workflow.transition(order, "cancelled", actor=actor, reason=reason.strip())


def close_order(*, actor, order: PurchaseOrder, reason: str) -> None:
    """Nothing more is expected (everything arrived, or the supplier will not deliver the rest). Ends receiving."""
    rbac.require_perm(actor, CREATE, order.company_id, order.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to close an order.", code="reason_required")
    if order.status != "approved":
        raise Conflict(f"Only an approved order can be closed; this one is {order.status}.", code="not_open")
    with transaction.atomic():
        workflow.transition(order, "processing", actor=actor, reason=reason.strip())
        workflow.transition(order, "completed", actor=actor, reason=reason.strip())


def receipt_state(order: PurchaseOrder) -> str:
    """not_received, partly_received or fully_received, from the lines' received quantities."""
    rows = list(PurchaseOrderLine.objects.unscoped().filter(order=order).values_list("quantity", "received_quantity"))
    got = sum(r for _, r in rows)
    if got == 0:
        return "not_received"
    return "fully_received" if all(r >= q for q, r in rows) else "partly_received"
