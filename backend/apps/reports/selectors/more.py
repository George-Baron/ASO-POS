"""More read-only reports: low stock, purchases, production and payroll cost."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Count, Sum

from apps.core.services import rbac
from apps.inventory.models import ReorderLevel, StockQuant
from apps.manufacturing.models import ProductionOrder, ProductionReceipt
from apps.payroll.models import PayRun
from apps.purchasing.models import SupplierBill
from apps.reports.selectors.reports import STOCK_VIEW, _range

ZERO = Decimal(0)
PURCHASING_VIEW, PRODUCTION_VIEW, PAYROLL_VIEW = "reports.purchasing.view", "reports.production.view", "reports.payroll.view"


def low_stock(user, company_id: int, branch_id: int | None = None) -> dict:
    """Items at or below their reorder level at a branch. Items with no reorder level are not in this report."""
    rbac.require_company_perm(user, STOCK_VIEW, company_id)
    levels = ReorderLevel.objects.for_user(user).filter(company_id=company_id).select_related("variant__product", "branch")
    if branch_id:
        levels = levels.filter(branch_id=branch_id)
    held = {(r["branch_id"], r["variant_id"]): r["q"] for r in StockQuant.objects.for_user(user).filter(company_id=company_id).values("branch_id", "variant_id").annotate(q=Sum("quantity"))}
    rows = []
    for lv in levels:
        have = held.get((lv.branch_id, lv.variant_id), ZERO)
        if have <= lv.min_quantity:
            rows.append(dict(branch=lv.branch_id, branch_name=lv.branch.name, variant=lv.variant_id, sku=lv.variant.sku, name=lv.variant.product.name, on_hand=have,
                             minimum=lv.min_quantity, shortfall=lv.min_quantity - have, reorder_quantity=lv.reorder_quantity))
    rows.sort(key=lambda r: (r["branch_name"], r["sku"]))
    return dict(company=company_id, branch=branch_id, rows=rows, checked=levels.count())


def purchases(user, company_id: int, date_from: date, date_to: date, branch_id: int | None = None) -> dict:
    """Supplier bills entered in the period (not reversed), by supplier."""
    rbac.require_company_perm(user, PURCHASING_VIEW, company_id)
    _range(date_from, date_to)
    qs = SupplierBill.objects.for_user(user).filter(company_id=company_id, invoice_date__gte=date_from, invoice_date__lte=date_to, reversal__isnull=True)
    if branch_id:
        qs = qs.filter(branch_id=branch_id)
    rows = [dict(supplier=r["supplier_id"], code=r["supplier__code"], name=r["supplier__name"], bills=r["n"], total=r["t"] or ZERO, price_variance=r["v"] if r["v"] is not None else ZERO)
            for r in qs.values("supplier_id", "supplier__code", "supplier__name").annotate(n=Count("id"), t=Sum("total"), v=Sum("variance_total")).order_by("-t", "supplier__code")]
    return dict(company=company_id, branch=branch_id, date_from=date_from, date_to=date_to, rows=rows,
                totals=dict(bills=sum(r["bills"] for r in rows), total=sum((r["total"] for r in rows), ZERO), price_variance=sum((r["price_variance"] for r in rows), ZERO)))


def production(user, company_id: int, date_from: date, date_to: date, branch_id: int | None = None) -> dict:
    """What production finished in the period (completions not reversed), by finished product, and what is still open."""
    rbac.require_company_perm(user, PRODUCTION_VIEW, company_id)
    _range(date_from, date_to)
    qs = ProductionReceipt.objects.for_user(user).filter(order__company_id=company_id, created_at__date__gte=date_from, created_at__date__lte=date_to, reversal__isnull=True)
    if branch_id:
        qs = qs.filter(order__branch_id=branch_id)
    rows = []
    for r in qs.values("order__output_variant_id", "order__output_variant__sku", "order__output_variant__product__name").annotate(
            n=Count("id"), good=Sum("good_quantity"), rej=Sum("rejected_quantity"), mat=Sum("materials_cost"), conv=Sum("conversion_cost")).order_by("order__output_variant__sku"):
        total = (r["mat"] or ZERO) + (r["conv"] or ZERO)
        good = r["good"] or ZERO
        rows.append(dict(variant=r["order__output_variant_id"], sku=r["order__output_variant__sku"], name=r["order__output_variant__product__name"], orders=r["n"], good=good,
                         rejected=r["rej"] or ZERO, materials_cost=r["mat"] or ZERO, conversion_cost=r["conv"] or ZERO, total_cost=total,
                         average_unit_cost=(total / good).quantize(Decimal("0.0001")) if good else ZERO))
    open_orders = ProductionOrder.objects.for_user(user).filter(company_id=company_id, status__in=["draft", "released", "in_progress"])
    if branch_id:
        open_orders = open_orders.filter(branch_id=branch_id)
    return dict(company=company_id, branch=branch_id, date_from=date_from, date_to=date_to, rows=rows, open_orders=open_orders.count(),
                totals=dict(orders=sum(r["orders"] for r in rows), total_cost=sum((r["total_cost"] for r in rows), ZERO)))


def payroll_cost(user, company_id: int, date_from: date, date_to: date, branch_id: int | None = None) -> dict:
    """Pay runs posted in the period (not reversed or cancelled): what staff cost."""
    rbac.require_company_perm(user, PAYROLL_VIEW, company_id)
    _range(date_from, date_to)
    qs = PayRun.objects.for_user(user).filter(company_id=company_id, status__in=["posted", "paid"], posted_on__gte=date_from, posted_on__lte=date_to).select_related("branch")
    if branch_id:
        qs = qs.filter(branch_id=branch_id)
    rows = [dict(run=r.pk, reference=r.reference, branch_name=r.branch.name, period_start=r.period_start, period_end=r.period_end, status=r.status, gross=r.total_gross,
                 deductions=r.total_deductions, tax=r.total_tax, net=r.total_net, employer_cost=r.total_employer, total_cost=r.total_gross + r.total_employer) for r in qs.order_by("period_start", "pk")]
    return dict(company=company_id, branch=branch_id, date_from=date_from, date_to=date_to, rows=rows,
                totals={k: sum((r[k] for r in rows), ZERO) for k in ("gross", "deductions", "tax", "net", "employer_cost", "total_cost")})
