"""Read-only business reports. Every query goes through ``for_user``, so a user only ever sees the branches they may.

Sales figures count till and online-shop sales, leave out voided sales, and take off completed returns (on the day the return was
completed). Customer invoices raised from quotations and orders are a separate document and are not in these figures.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.accounting.models import JournalLine
from apps.core.exceptions import ValidationFailure
from apps.core.services import rbac
from apps.inventory.models import StockLayer
from apps.purchasing.models import PurchasingAccounts
from apps.sales.models import PostingAccounts, Sale, SaleLine, SalePayment, SaleReturn, SaleVoid

ZERO = Decimal(0)
SALES_VIEW, STOCK_VIEW = "reports.sales.view", "reports.stock.view"
MAX_DAYS = 400


def _range(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise ValidationFailure("The end date is before the start date.", code="bad_dates")
    if (date_to - date_from).days > MAX_DAYS:
        raise ValidationFailure(f"Choose a range of at most {MAX_DAYS} days.", code="range_too_long")


def _sales(user, company_id: int, date_from: date, date_to: date, branch_id: int | None):
    voided = SaleVoid.objects.for_user(user).filter(company_id=company_id).values("sale_id")
    qs = Sale.objects.for_user(user).filter(company_id=company_id, sold_at__date__gte=date_from, sold_at__date__lte=date_to).exclude(pk__in=voided)
    return qs.filter(branch_id=branch_id) if branch_id else qs


def _returns(user, company_id: int, date_from: date, date_to: date, branch_id: int | None):
    qs = SaleReturn.objects.for_user(user).filter(company_id=company_id, status="completed", completed_at__date__gte=date_from, completed_at__date__lte=date_to)
    return qs.filter(branch_id=branch_id) if branch_id else qs


def sales_summary(user, company_id: int, date_from: date, date_to: date, branch_id: int | None = None) -> dict:
    rbac.require_company_perm(user, SALES_VIEW, company_id)
    _range(date_from, date_to)
    sales = _sales(user, company_id, date_from, date_to, branch_id)
    days: dict[date, dict] = defaultdict(lambda: dict(sales=0, net_sales=ZERO, tax=ZERO, total=ZERO, cost=ZERO, returns=ZERO, returns_cost=ZERO))
    for r in sales.annotate(d=TruncDate("sold_at")).values("d").annotate(n=Count("id"), sub=Sum("subtotal"), tax=Sum("tax_total"), tot=Sum("total")):
        x = days[r["d"]]
        x["sales"], x["net_sales"], x["tax"], x["total"] = r["n"], r["sub"] or ZERO, r["tax"] or ZERO, r["tot"] or ZERO
    for r in (SaleLine.objects.for_user(user).filter(sale__in=sales).annotate(d=TruncDate("sale__sold_at")).values("d").annotate(c=Sum("cost_amount"))):
        days[r["d"]]["cost"] = r["c"] or ZERO
    for r in _returns(user, company_id, date_from, date_to, branch_id).annotate(d=TruncDate("completed_at")).values("d").annotate(sub=Sum("subtotal"), c=Sum("cost_total")):
        days[r["d"]]["returns"], days[r["d"]]["returns_cost"] = r["sub"] or ZERO, r["c"] or ZERO
    rows, tot = [], dict(sales=0, net_sales=ZERO, tax=ZERO, total=ZERO, cost=ZERO, returns=ZERO)
    for d in sorted(days):
        x = days[d]
        net, cost = x["net_sales"] - x["returns"], x["cost"] - x["returns_cost"]
        rows.append(dict(date=d, sales=x["sales"], sales_before_returns=x["net_sales"], returns=x["returns"], net_sales=net, tax=x["tax"], cost=cost, gross_profit=net - cost))
        tot["sales"] += x["sales"]
        tot["net_sales"] += net
        tot["tax"] += x["tax"]
        tot["total"] += x["total"]
        tot["cost"] += cost
        tot["returns"] += x["returns"]
    tot["gross_profit"] = tot["net_sales"] - tot["cost"]
    methods = {r["method"]: r["a"] or ZERO for r in SalePayment.objects.for_user(user).filter(sale__in=sales).values("method").annotate(a=Sum("amount"))}
    return dict(company=company_id, branch=branch_id, date_from=date_from, date_to=date_to, rows=rows, totals=tot, by_method=[dict(method=m, amount=a) for m, a in sorted(methods.items())])


def top_products(user, company_id: int, date_from: date, date_to: date, branch_id: int | None = None, limit: int = 20) -> dict:
    rbac.require_company_perm(user, SALES_VIEW, company_id)
    _range(date_from, date_to)
    limit = max(1, min(int(limit), 100))
    sales = _sales(user, company_id, date_from, date_to, branch_id)
    agg = (SaleLine.objects.for_user(user).filter(sale__in=sales).values("variant_id", "variant__sku", "variant__product__name")
           .annotate(q=Sum("quantity"), net=Sum("net_amount"), cost=Sum("cost_amount")).order_by("-net", "variant__sku")[:limit])
    rows = [dict(variant=r["variant_id"], sku=r["variant__sku"], name=r["variant__product__name"], quantity=r["q"], net_sales=r["net"], cost=r["cost"], gross_profit=r["net"] - r["cost"]) for r in agg]
    return dict(company=company_id, branch=branch_id, date_from=date_from, date_to=date_to, rows=rows, note="Before returns: a return is not matched back to a product here.")


def stock_valuation(user, company_id: int, branch_id: int | None = None) -> dict:
    rbac.require_company_perm(user, STOCK_VIEW, company_id)
    qs = StockLayer.objects.for_user(user).filter(company_id=company_id, remaining__gt=0)
    if branch_id:
        qs = qs.filter(branch_id=branch_id)
    per: dict[tuple, dict] = {}
    for b, br, v, sku, name, rem, cost in qs.values_list("branch_id", "branch__name", "variant_id", "variant__sku", "variant__product__name", "remaining", "unit_cost"):
        x = per.setdefault((b, v), dict(branch=b, branch_name=br, variant=v, sku=sku, name=name, quantity=ZERO, value=ZERO))
        x["quantity"] += rem
        x["value"] += rem * cost
    rows = sorted(per.values(), key=lambda r: (r["branch_name"], r["sku"]))
    for r in rows:
        r["value"] = r["value"].quantize(Decimal("0.0001"))
        r["average_cost"] = (r["value"] / r["quantity"]).quantize(Decimal("0.0001")) if r["quantity"] else ZERO
    branches: dict[int, dict] = {}
    for r in rows:
        b = branches.setdefault(r["branch"], dict(branch=r["branch"], branch_name=r["branch_name"], items=0, value=ZERO))
        b["items"] += 1
        b["value"] += r["value"]
    return dict(company=company_id, rows=rows, branches=list(branches.values()), total_value=sum((b["value"] for b in branches.values()), ZERO))


def _balance(user, company_id: int, account_id: int | None) -> Decimal | None:
    if not account_id:
        return None
    r = JournalLine.objects.for_user(user).filter(entry__company_id=company_id, account_id=account_id).aggregate(d=Sum("debit"), c=Sum("credit"))
    return (r["d"] or ZERO) - (r["c"] or ZERO)


def dashboard(user, company_id: int) -> dict:
    """Headline figures. Each section appears only if the user holds the permission for it."""
    today = timezone.localdate()
    month_start = today.replace(day=1)
    out: dict = {"company": company_id, "as_of": today}
    # Tiles with nothing behind them are marked, so the screen says "No data yet" instead of showing a zero that looks like a result.
    out["has_data"] = dict(sales=Sale.objects.for_user(user).filter(company_id=company_id).exists(), stock=StockLayer.objects.for_user(user).filter(company_id=company_id).exists(),
                           ledger=JournalLine.objects.for_user(user).filter(entry__company_id=company_id).exists())
    if rbac.has_company_perm(user, SALES_VIEW, company_id):
        t = sales_summary(user, company_id, today, today)["totals"]
        m = sales_summary(user, company_id, month_start, today)["totals"]
        week = sales_summary(user, company_id, today - timedelta(days=6), today)
        out["sales"] = dict(today=t, month_to_date=m, last_7_days=[dict(date=r["date"], net_sales=r["net_sales"]) for r in week["rows"]])
    if rbac.has_company_perm(user, STOCK_VIEW, company_id):
        out["stock_value"] = stock_valuation(user, company_id)["total_value"]
    if rbac.has_company_perm(user, "accounting.journal.view", company_id):
        recv = PostingAccounts.objects.unscoped().filter(company_id=company_id).values_list("receivable_id", flat=True).first()
        pay = PurchasingAccounts.objects.unscoped().filter(company_id=company_id).values_list("payable_id", flat=True).first()
        owed_to_us = _balance(user, company_id, recv)
        owed_by_us = _balance(user, company_id, pay)
        out["owed_to_us"] = owed_to_us
        out["owed_by_us"] = None if owed_by_us is None else -owed_by_us
    return out
