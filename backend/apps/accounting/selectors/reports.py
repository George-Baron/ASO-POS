"""Accounting reads."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Sum

from apps.accounting.models import JournalLine
from apps.core.services import rbac

ZERO = Decimal(0)
VIEW = "accounting.journal.view"


def trial_balance(user, company_id: int, *, as_of: date | None = None) -> dict:
    """Gross debits and credits per account up to ``as_of`` (inclusive), limited to what ``user`` may see."""
    rbac.require_perm(user, VIEW, company_id)
    qs = JournalLine.objects.for_user(user).filter(entry__company_id=company_id)
    if as_of is not None:
        qs = qs.filter(entry__entry_date__lte=as_of)
    rows = []
    agg = qs.values("account_id", "account__code", "account__name", "account__type").annotate(d=Sum("debit"), c=Sum("credit"))
    for r in sorted(agg, key=lambda r: r["account__code"]):
        d, c = r["d"] or ZERO, r["c"] or ZERO
        rows.append({"account_id": r["account_id"], "code": r["account__code"], "name": r["account__name"],
                     "type": r["account__type"], "debit": d, "credit": c, "balance": d - c})
    return {"company": company_id, "as_of": as_of, "rows": rows, "total_debit": sum((r["debit"] for r in rows), ZERO),
            "total_credit": sum((r["credit"] for r in rows), ZERO)}
