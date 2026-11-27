"""Financial statements, read straight from the ledger (company-wide: needs the journal view permission across the company).

Income statement: income less expenses over a date range; year-end closing entries are left out so a closed year still shows its
profit. Balance sheet: assets, liabilities and equity as at a date, plus "current earnings not yet closed" (income less expenses
not yet moved to retained earnings), so assets always equal liabilities plus equity plus current earnings. No cash flow statement.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Sum

from apps.accounting.models import JournalLine
from apps.core.exceptions import ValidationFailure
from apps.core.services import rbac

ZERO = Decimal(0)
VIEW = "accounting.journal.view"
CLOSING = "year_end_close"


def _rows(company_id: int, *, types, start: date | None, end: date, include_closing: bool):
    qs = JournalLine.objects.unscoped().filter(entry__company_id=company_id, account__type__in=types, entry__entry_date__lte=end)
    if start is not None:
        qs = qs.filter(entry__entry_date__gte=start)
    if not include_closing:
        qs = qs.exclude(entry__source_type=CLOSING)
    agg = qs.values("account_id", "account__code", "account__name", "account__type").annotate(d=Sum("debit"), c=Sum("credit"))
    return sorted(({"account_id": r["account_id"], "code": r["account__code"], "name": r["account__name"], "type": r["account__type"],
                    "debit": r["d"] or ZERO, "credit": r["c"] or ZERO} for r in agg), key=lambda r: r["code"])


def _credit_side(rows):  # income, liabilities, equity
    return [{**r, "amount": r["credit"] - r["debit"]} for r in rows if r["credit"] != r["debit"]]


def _debit_side(rows):  # assets, expenses
    return [{**r, "amount": r["debit"] - r["credit"]} for r in rows if r["credit"] != r["debit"]]


def income_statement(user, company_id: int, *, start: date, end: date) -> dict:
    rbac.require_company_perm(user, VIEW, company_id)
    if end < start:
        raise ValidationFailure("The end date cannot be before the start date.", code="bad_dates")
    rows = _rows(company_id, types=["income", "expense"], start=start, end=end, include_closing=False)
    income = _credit_side([r for r in rows if r["type"] == "income"])
    expenses = _debit_side([r for r in rows if r["type"] == "expense"])
    ti, te = sum((r["amount"] for r in income), ZERO), sum((r["amount"] for r in expenses), ZERO)
    return {"company": company_id, "start": start, "end": end, "income": income, "expenses": expenses,
            "total_income": ti, "total_expenses": te, "net_income": ti - te}


def balance_sheet(user, company_id: int, *, as_of: date) -> dict:
    rbac.require_company_perm(user, VIEW, company_id)
    rows = _rows(company_id, types=["asset", "liability", "equity", "income", "expense"], start=None, end=as_of, include_closing=True)
    assets = _debit_side([r for r in rows if r["type"] == "asset"])
    liabilities = _credit_side([r for r in rows if r["type"] == "liability"])
    equity = _credit_side([r for r in rows if r["type"] == "equity"])
    pl = [r for r in rows if r["type"] in ("income", "expense")]
    earnings = sum((r["credit"] - r["debit"] for r in pl), ZERO)
    ta, tl, te = (sum((r["amount"] for r in x), ZERO) for x in (assets, liabilities, equity))
    return {"company": company_id, "as_of": as_of, "assets": assets, "liabilities": liabilities, "equity": equity,
            "current_earnings": earnings, "total_assets": ta, "total_liabilities": tl, "total_equity": te + earnings,
            "balanced": ta == tl + te + earnings}


def closing_balances(company_id: int, start: date, end: date):
    """Income and expense balances over a range, excluding earlier closing entries: what a year-end close moves."""
    return _rows(company_id, types=["income", "expense"], start=start, end=end, include_closing=False)


__all__ = ["balance_sheet", "closing_balances", "income_statement"]
