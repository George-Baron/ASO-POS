"""Report endpoints. Read-only; the selectors check the permission and narrow everything to what the user may see."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import ValidationFailure
from apps.reports.selectors import more, reports

COMPANY = OpenApiParameter("company", OpenApiTypes.INT, required=True)
BRANCH = OpenApiParameter("branch", OpenApiTypes.INT, required=False)
FROM = OpenApiParameter("date_from", OpenApiTypes.DATE, required=True)
TO = OpenApiParameter("date_to", OpenApiTypes.DATE, required=True)


def _plain(v):
    """Money goes out as strings, like everywhere else in the API, never as floats."""
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


def _int(request, name: str, required=True):
    raw = request.query_params.get(name)
    if raw in (None, ""):
        if required:
            raise ValidationFailure(f"{name} is required.", code="missing_parameter")
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValidationFailure(f"{name} must be a number.", code="bad_parameter") from None


def _date(request, name: str) -> date:
    try:
        return date.fromisoformat(request.query_params.get(name, ""))
    except ValueError:
        raise ValidationFailure(f"{name} must be a date (YYYY-MM-DD).", code="bad_parameter") from None


class SalesSummaryView(APIView):
    @extend_schema(parameters=[COMPANY, BRANCH, FROM, TO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(_plain(reports.sales_summary(request.user, _int(request, "company"), _date(request, "date_from"), _date(request, "date_to"), _int(request, "branch", False))))


class TopProductsView(APIView):
    @extend_schema(parameters=[COMPANY, BRANCH, FROM, TO, OpenApiParameter("limit", OpenApiTypes.INT, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(_plain(reports.top_products(request.user, _int(request, "company"), _date(request, "date_from"), _date(request, "date_to"), _int(request, "branch", False),
                                             _int(request, "limit", False) or 20)))


class StockValuationView(APIView):
    @extend_schema(parameters=[COMPANY, BRANCH], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(_plain(reports.stock_valuation(request.user, _int(request, "company"), _int(request, "branch", False))))


class DashboardView(APIView):
    @extend_schema(parameters=[COMPANY], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(_plain(reports.dashboard(request.user, _int(request, "company"))))


def _csv_response(name: str, headers: list[str], rows: list[list]):
    """A spreadsheet-safe CSV. Cells that start with = + - @ are prefixed so a spreadsheet never runs them as formulas."""
    import csv

    from django.http import HttpResponse

    def safe(v):
        s = "" if v is None else str(v)
        return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") and not _is_number(s) else s

    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{name}.csv"'
    w = csv.writer(resp)
    w.writerow(headers)
    for r in rows:
        w.writerow([safe(c) for c in r])
    return resp


def _is_number(s: str) -> bool:
    try:
        Decimal(s)
        return True
    except Exception:
        return False


def _respond(request, name: str, data: dict, columns: list[str]):
    data = _plain(data)
    if request.query_params.get("export") == "csv":
        return _csv_response(name, columns, [[r.get(c) for c in columns] for r in data["rows"]])
    return Response(data)


class LowStockView(APIView):
    @extend_schema(parameters=[COMPANY, BRANCH, OpenApiParameter("export", OpenApiTypes.STR, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        data = more.low_stock(request.user, _int(request, "company"), _int(request, "branch", False))
        return _respond(request, "low-stock", data, ["branch_name", "sku", "name", "on_hand", "minimum", "shortfall", "reorder_quantity"])


class PurchasesView(APIView):
    @extend_schema(parameters=[COMPANY, BRANCH, FROM, TO, OpenApiParameter("export", OpenApiTypes.STR, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        data = more.purchases(request.user, _int(request, "company"), _date(request, "date_from"), _date(request, "date_to"), _int(request, "branch", False))
        return _respond(request, "purchases", data, ["code", "name", "bills", "total", "price_variance"])


class ProductionReportView(APIView):
    @extend_schema(parameters=[COMPANY, BRANCH, FROM, TO, OpenApiParameter("export", OpenApiTypes.STR, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        data = more.production(request.user, _int(request, "company"), _date(request, "date_from"), _date(request, "date_to"), _int(request, "branch", False))
        return _respond(request, "production", data, ["sku", "name", "orders", "good", "rejected", "materials_cost", "conversion_cost", "total_cost", "average_unit_cost"])


class PayrollCostView(APIView):
    @extend_schema(parameters=[COMPANY, BRANCH, FROM, TO, OpenApiParameter("export", OpenApiTypes.STR, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        data = more.payroll_cost(request.user, _int(request, "company"), _date(request, "date_from"), _date(request, "date_to"), _int(request, "branch", False))
        return _respond(request, "payroll-cost", data, ["reference", "branch_name", "period_start", "period_end", "status", "gross", "deductions", "tax", "net", "employer_cost", "total_cost"])
