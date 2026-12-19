"""Budgets by account, branch and period. Written as a draft, approved by someone other than the author, then locked. Actual comes only from posted journals."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum

from apps.accounting.models import Account, Budget, BudgetLine, FiscalPeriod, JournalLine
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac

VIEW, MANAGE, REVIEW = "accounting.budget.view", "accounting.budget.manage", "accounting.budget.review"
ZERO = Decimal(0)


def create_budget(*, actor, company: Company, name: str, start_date: date, end_date: date) -> Budget:
    rbac.require_perm(actor, MANAGE, company.pk)
    name = (name or "").strip()[:120]
    if not name:
        raise ValidationFailure("Give the budget a name.", code="name_required")
    if end_date < start_date:
        raise ValidationFailure("The budget ends before it starts.", code="bad_period")
    if Budget.objects.unscoped().filter(company=company, name=name).exists():
        raise Conflict("A budget with this name exists.", code="name_exists")
    b = Budget.objects.unscoped().create(company=company, name=name, start_date=start_date, end_date=end_date, created_by=actor)
    audit.record(action="accounting.budget.created", actor=actor, obj=b, after={"name": name})
    return b


def set_lines(*, actor, budget: Budget, lines: list[dict]) -> Budget:
    """Replace all lines of a draft. Each line: account, branch (or none), period, amount."""
    rbac.require_perm(actor, MANAGE, budget.company_id)
    with transaction.atomic():
        b = Budget.objects.unscoped().select_for_update().get(pk=budget.pk)
        if b.status != "draft":
            raise Conflict("An approved budget is locked. Write a new one.", code="budget_locked")
        seen, rows = set(), []
        for ln in lines:
            acct = Account.objects.unscoped().filter(pk=ln.get("account"), company_id=b.company_id).first()
            if acct is None or acct.type not in ("income", "expense") or not acct.is_postable:
                raise ValidationFailure("Budget lines go on income or expense accounts of this company.", code="bad_account")
            per = FiscalPeriod.objects.unscoped().filter(pk=ln.get("period"), company_id=b.company_id).first()
            if per is None or per.start_date < b.start_date or per.end_date > b.end_date:
                raise ValidationFailure("Each line needs a period inside the budget dates.", code="bad_period")
            branch = None
            if ln.get("branch"):
                branch = Branch.objects.unscoped().filter(pk=ln["branch"], company_id=b.company_id).first()
                if branch is None:
                    raise ValidationFailure("Unknown branch.", code="bad_branch")
            try:
                amt = Decimal(str(ln.get("amount")))
            except (InvalidOperation, ValueError):
                raise ValidationFailure("Each amount must be a number.", code="bad_number") from None
            if not amt.is_finite() or amt < 0 or amt != amt.quantize(Decimal("0.0001")):
                raise ValidationFailure("An amount is zero or more, with at most 4 decimals.", code="bad_amount")
            key = (acct.pk, branch.pk if branch else None, per.pk)
            if key in seen:
                raise ValidationFailure("The same account, branch and period appears twice.", code="duplicate_line")
            seen.add(key)
            rows.append(BudgetLine(budget=b, account=acct, branch=branch, period=per, amount=amt))
        b.lines.all().delete()
        BudgetLine.objects.bulk_create(rows)
        audit.record(action="accounting.budget.lines_set", actor=actor, obj=b, after={"lines": len(rows)})
    return b


def approve(*, actor, budget: Budget) -> Budget:
    rbac.require_perm(actor, REVIEW, budget.company_id)
    with transaction.atomic():
        b = Budget.objects.unscoped().select_for_update().get(pk=budget.pk)
        if b.created_by_id == actor.pk:
            raise Conflict("A different person must approve a budget you wrote.", code="same_person")
        if b.status != "draft":
            raise Conflict("Already approved.", code="bad_state")
        if not b.lines.exists():
            raise Conflict("The budget has no lines.", code="no_lines")
        b.status, b.approved_by = "approved", actor
        b.save()
        audit.record(action="accounting.budget.approved", actor=actor, obj=b, after={"name": b.name})
    return b


def actual(company_id: int, account: Account, period: FiscalPeriod, branch_id: int | None) -> Decimal:
    """What the posted journals say for this account in the period (income: credits less debits; expense: debits less credits)."""
    qs = JournalLine.objects.unscoped().filter(account=account, entry__company_id=company_id, entry__entry_date__gte=period.start_date, entry__entry_date__lte=period.end_date)
    if branch_id:
        qs = qs.filter(entry__branch_id=branch_id)
    t = qs.aggregate(d=Sum("debit"), c=Sum("credit"))
    d, c = t["d"] or ZERO, t["c"] or ZERO
    return c - d if account.type == "income" else d - c


def vs_actual(actor, budget: Budget) -> dict:
    rbac.require_perm(actor, VIEW, budget.company_id)
    out, tot = [], {"income": [ZERO, ZERO], "expense": [ZERO, ZERO]}
    for ln in budget.lines.select_related("account", "period", "branch").order_by("account__code", "period__start_date"):
        a = actual(budget.company_id, ln.account, ln.period, ln.branch_id)
        out.append({"account": ln.account_id, "account_code": ln.account.code, "account_name": ln.account.name, "type": ln.account.type, "branch": ln.branch_id,
                    "period": ln.period_id, "period_name": ln.period.name, "budget": str(ln.amount), "actual": str(a), "variance": str(a - ln.amount)})
        tot[ln.account.type][0] += ln.amount
        tot[ln.account.type][1] += a
    return {"budget": budget.pk, "name": budget.name, "status": budget.status, "lines": out, "totals": {k: {"budget": str(v[0]), "actual": str(v[1])} for k, v in tot.items()}}
