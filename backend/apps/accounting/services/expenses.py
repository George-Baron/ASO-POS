"""Expenses with receipts and approval, and petty cash. An expense is entered, approved by a different person through the approval engine, then posted:
debit the expense account, credit the bank, cash or petty-cash account (less any withholding tax, which is credited to the tax account of a reviewed rule)."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum

from apps.accounting.models import (
    Account,
    Expense,
    JournalLine,
    PettyCashFund,
    PettyReplenishment,
    TaxRuleSet,
)
from apps.accounting.services import taxrules
from apps.accounting.services.posting import JLine, post_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, User
from apps.core.services import approvals, audit, numbering, rbac
from apps.core.services.status_triggers import status_change

VIEW, CREATE, POST, PETTY = "accounting.expense.view", "accounting.expense.create", "accounting.expense.post", "accounting.pettycash.manage"
ZERO, FOUR = Decimal(0), Decimal("0.0001")
DOC_TYPE = "expense"


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def _money(v, what="amount") -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"The {what} must be a number.", code="bad_number") from None
    if not d.is_finite() or d <= 0 or d != d.quantize(FOUR):
        raise ValidationFailure(f"The {what} must be more than zero, with at most 4 decimals.", code="bad_amount")
    return d


def _acct(company, pk, types, label):
    a = Account.objects.unscoped().filter(pk=pk, company=company).first() if pk else None
    if a is None or a.type not in types or not a.is_postable or not a.is_active:
        raise ValidationFailure(f"Pick an active {label} account of this company.", code="bad_account")
    return a


def balance(fund: PettyCashFund) -> Decimal:
    """What the fund holds now, read from posted journals on its own account."""
    t = JournalLine.objects.unscoped().filter(account_id=fund.account_id).aggregate(d=Sum("debit"), c=Sum("credit"))
    return (t["d"] or ZERO) - (t["c"] or ZERO)


# ---- petty cash -----------------------------------------------------------------------------------------------------
def create_fund(*, actor, company: Company, name: str, account_id: int, custodian: User, float_amount, branch: Branch | None = None) -> PettyCashFund:
    rbac.require_perm(actor, PETTY, company.pk)
    acct = _acct(company, account_id, ("asset",), "asset")
    if PettyCashFund.objects.unscoped().filter(account=acct).exists():
        raise Conflict("That account already belongs to a petty cash fund.", code="account_in_use")
    f = PettyCashFund.objects.unscoped().create(company=company, branch=branch, name=(name or "").strip()[:100] or "Petty cash", account=acct, custodian=custodian,
                                                 float_amount=_money(float_amount, "float"))
    audit.record(action="accounting.pettycash.created", actor=actor, obj=f, after={"float": str(f.float_amount), "account": acct.pk})
    return f


def replenish(*, actor, fund: PettyCashFund, from_account_id: int, entry_date: date) -> PettyReplenishment:
    """Top the fund back up to its float from a bank or cash account. The amount is what is missing, worked out from the books, not typed."""
    rbac.require_perm(actor, PETTY, fund.company_id)
    with transaction.atomic():
        f = PettyCashFund.objects.unscoped().select_for_update().select_related("company").get(pk=fund.pk)
        src = _acct(f.company, from_account_id, ("asset",), "bank or cash")
        if src.pk == f.account_id:
            raise ValidationFailure("Replenish from a different account.", code="bad_account")
        missing = f.float_amount - balance(f)
        if missing <= 0:
            raise Conflict("The fund is already at its float. Nothing to replenish.", code="nothing_to_replenish")
        n = PettyReplenishment.objects.unscoped().filter(fund=f).count() + 1
        e = post_entry(actor=actor, company=f.company, branch=f.branch, entry_date=entry_date, source_type="petty_replenish", source_id=f"{f.pk}-{n}",
                       memo=f"Replenish {f.name}", lines=[JLine(f.account_id, debit=missing, description=f.name), JLine(src.pk, credit=missing, description=f.name)])
        row = PettyReplenishment.objects.unscoped().create(company=f.company, fund=f, amount=missing, from_account=src, entry_date=entry_date, journal_id=e.pk, by=actor)
        audit.record(action="accounting.pettycash.replenished", actor=actor, obj=f, after={"amount": str(missing), "journal": e.reference})
    return row


# ---- expenses -------------------------------------------------------------------------------------------------------
def create_expense(*, actor, company: Company, branch: Branch | None, expense_date: date, payee: str, account_id: int, amount, description: str = "",
                   pay_from_id: int | None = None, petty_fund_id: int | None = None, receipt_ref: str = "", no_receipt_reason: str = "",
                   wht_rule_id: int | None = None) -> Expense:
    rbac.require_perm(actor, CREATE, company.pk, branch.pk if branch else None)
    payee = (payee or "").strip()[:200]
    if not payee:
        raise ValidationFailure("Say who was paid.", code="payee_required")
    receipt_ref, why = (receipt_ref or "").strip()[:100], (no_receipt_reason or "").strip()[:300]
    if not receipt_ref and not why:
        raise ValidationFailure("Give the receipt number, or say why there is no receipt.", code="receipt_required")
    acct = _acct(company, account_id, ("expense",), "expense")
    if bool(pay_from_id) == bool(petty_fund_id):
        raise ValidationFailure("Pay from a bank or cash account, or from a petty cash fund, not both and not neither.", code="payment_source")
    pay = _acct(company, pay_from_id, ("asset",), "bank or cash") if pay_from_id else None
    fund = None
    if petty_fund_id:
        fund = PettyCashFund.objects.unscoped().filter(pk=petty_fund_id, company=company, is_active=True).first()
        if fund is None:
            raise ValidationFailure("Unknown petty cash fund.", code="bad_fund")
    rule = None
    if wht_rule_id:
        rule = TaxRuleSet.objects.unscoped().filter(pk=wht_rule_id, company=company, kind="wht").first()
        if rule is None:
            raise ValidationFailure("Unknown withholding tax rule.", code="bad_rule")
    with transaction.atomic():
        ex = Expense.objects.unscoped().create(company=company, branch=branch, reference=numbering.allocate(company=company, doc_type="expense", branch=branch),
                                               expense_date=expense_date, payee=payee, description=(description or "")[:300], account=acct, amount=_money(amount),
                                               wht_rule=rule, pay_from=pay, petty_fund=fund, receipt_ref=receipt_ref, no_receipt_reason=why, created_by=actor)
        audit.record(action="accounting.expense.created", actor=actor, obj=ex, after={"reference": ex.reference, "amount": str(ex.amount)})
    return ex


def _move(actor, ex: Expense, to: str, why: str):
    ex.status = to
    with status_change(actor, why):
        ex.save()


def submit_expense(*, actor, expense: Expense) -> Expense:
    rbac.require_perm(actor, CREATE, expense.company_id)
    with transaction.atomic():
        e = Expense.objects.unscoped().select_for_update().select_related("company").get(pk=expense.pk)
        if e.status != "draft":
            raise Conflict("Only a draft expense can be sent for approval.", code="bad_state")
        _move(actor, e, "pending_approval", "sent for approval")
        approvals.submit(actor=actor, company=e.company, branch=e.branch, doc_type=DOC_TYPE, doc_id=str(e.pk), amount=e.amount,
                         summary=f"{e.reference} {e.payee} {e.amount}" + ("" if e.receipt_ref else f" (no receipt: {e.no_receipt_reason})"))
        e.refresh_from_db()
    return e


def on_approval(payload: dict, to: str) -> None:
    if payload.get("doc_type") != DOC_TYPE:
        return
    e = Expense.objects.unscoped().select_for_update().filter(pk=payload.get("doc_id")).first()
    if e is None or e.status != "pending_approval":
        return
    actor = User.objects.filter(pk=payload["actor_id"]).first() if payload.get("actor_id") else None
    _move(actor, e, to, "approved" if to == "approved" else "not approved")


def cancel_expense(*, actor, expense: Expense, reason: str) -> Expense:
    rbac.require_perm(actor, CREATE, expense.company_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required.", code="reason_required")
    with transaction.atomic():
        e = Expense.objects.unscoped().select_for_update().get(pk=expense.pk)
        if e.status not in ("draft", "rejected"):
            raise Conflict("Only a draft or refused expense can be cancelled.", code="bad_state")
        e.note = reason
        _move(actor, e, "cancelled", reason)
    return e


def post_expense(*, actor, expense: Expense, entry_date: date | None = None) -> Expense:
    rbac.require_perm(actor, POST, expense.company_id, expense.branch_id)
    with transaction.atomic():
        e = Expense.objects.unscoped().select_for_update(of=("self",)).select_related("company", "branch", "petty_fund", "wht_rule").get(pk=expense.pk)
        if e.status != "approved":
            raise Conflict("Only an approved expense can be posted.", code="not_approved")
        day = entry_date or e.expense_date
        wht = ZERO
        if e.wht_rule_id:
            rule = taxrules.active_rule(e.company_id, "wht", e.wht_rule.name, e.expense_date)
            wht = _q(e.amount * rule.rate_percent / 100)
            e.wht_rule, e.wht_percent, e.wht_amount = rule, rule.rate_percent, wht
        net = e.amount - wht
        if e.petty_fund_id:
            cash_id = e.petty_fund.account_id
            if balance(e.petty_fund) < net:
                raise Conflict("The petty cash fund does not hold enough. Replenish it first.", code="insufficient_float")
        else:
            cash_id = e.pay_from_id
        lines = [JLine(e.account_id, debit=e.amount, description=e.reference), JLine(cash_id, credit=net, description=e.reference)]
        if wht:
            lines.append(JLine(e.wht_rule.account_id, credit=wht, description=f"{e.reference} withholding"))
        je = post_entry(actor=actor, company=e.company, branch=e.branch, entry_date=day, source_type="expense", source_id=str(e.pk), memo=f"{e.reference} {e.payee}"[:500], lines=lines)
        e.journal_id, e.posted_by = je.pk, actor
        _move(actor, e, "posted", "posted")
        audit.record(action="accounting.expense.posted", actor=actor, obj=e, after={"journal": je.reference, "net": str(net), "wht": str(wht)})
    return e


def expenses_for(actor, company_id: int):
    rbac.require_perm(actor, VIEW, company_id)
    return Expense.objects.unscoped().filter(company_id=company_id).select_related("account", "petty_fund").order_by("-id")


def funds_for(actor, company_id: int):
    rbac.require_perm(actor, VIEW, company_id)
    return PettyCashFund.objects.unscoped().filter(company_id=company_id).select_related("account", "custodian").order_by("name")
