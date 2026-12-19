"""Sales commission. Reps and rates are typed by the company. Qualifying sales are posted sales (till, online and invoices) before tax, minus
completed returns of those sales. A run is calculated, approved by a different person through the approval engine, then posted as an expense
and an amount owed to reps. Nothing here pays anyone."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum

from apps.accounting.models import Account
from apps.accounting.services.posting import JLine, post_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company, User
from apps.core.services import approvals, audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.sales.models import CommissionAccounts, CommissionLine, CommissionRun, Sale, SalesInvoice, SalesRep
from apps.sales.models.returns import SaleReturn

MANAGE, POST, VIEW = "sales.commission.manage", "sales.commission.post", "sales.commission.view"
ZERO, FOUR = Decimal(0), Decimal("0.0001")
DOC_TYPE = "commission_run"


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def set_rep(*, actor, company: Company, user: User, rate_percent, is_active: bool = True) -> SalesRep:
    rbac.require_perm(actor, MANAGE, company.pk)
    try:
        r = Decimal(str(rate_percent))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The rate must be a number.", code="bad_number") from None
    if not r.is_finite() or r < 0 or r > 100 or r != r.quantize(FOUR):
        raise ValidationFailure("The rate must be from 0 to 100, with at most 4 decimals.", code="bad_rate")
    row, created = SalesRep.objects.unscoped().get_or_create(company=company, user=user, defaults={"rate_percent": r, "is_active": is_active})
    before = None if created else {"rate": str(row.rate_percent), "active": row.is_active}
    if not created:
        row.rate_percent, row.is_active = r, is_active
        row.save(update_fields=["rate_percent", "is_active", "updated_at"])
    audit.record(action="sales.rep.set", actor=actor, obj=row, before=before, after={"rate": str(r), "active": is_active})
    return row


def set_accounts(*, actor, company: Company, expense_id: int, payable_id: int) -> CommissionAccounts:
    rbac.require_perm(actor, MANAGE, company.pk)
    exp = Account.objects.unscoped().filter(pk=expense_id, company=company).first()
    pay = Account.objects.unscoped().filter(pk=payable_id, company=company).first()
    if exp is None or exp.type != "expense":
        raise ValidationFailure("The commission expense account must be an expense account of this company.", code="bad_account")
    if pay is None or pay.type != "liability":
        raise ValidationFailure("The commission payable account must be a liability account of this company.", code="bad_account")
    row, _ = CommissionAccounts.objects.unscoped().update_or_create(company=company, defaults={"expense": exp, "payable": pay})
    audit.record(action="sales.commission.accounts_set", actor=actor, obj=row, after={"expense": exp.pk, "payable": pay.pk})
    return row


def _move(actor, run: CommissionRun, to: str, why: str):
    run.status = to
    with status_change(actor, why):
        run.save(update_fields=["status", "total", "posted_by", "posted_on", "note", "updated_at"])


def calculate_run(*, actor, company: Company, period_start, period_end, note: str = "") -> CommissionRun:
    rbac.require_perm(actor, MANAGE, company.pk)
    if period_end < period_start:
        raise ValidationFailure("The period ends before it starts.", code="bad_period")
    reps = list(SalesRep.objects.unscoped().filter(company=company))
    if not reps:
        raise Conflict("Add sales reps and their rates first.", code="no_reps")
    with transaction.atomic():
        clash = CommissionRun.objects.unscoped().select_for_update().filter(company=company, period_start__lte=period_end, period_end__gte=period_start) \
            .exclude(status__in=["cancelled", "rejected"]).first()
        if clash is not None:
            raise Conflict(f"Run {clash.reference} already covers part of this period. A sale is only paid commission once.", code="period_overlap")
        run = CommissionRun.objects.unscoped().create(company=company, reference=numbering.allocate(company=company, doc_type="commission_run", branch=None),
                                                      period_start=period_start, period_end=period_end, created_by=actor, note=(note or "")[:500])
        total = ZERO
        for rep in reps:
            if not rep.is_active:
                continue
            sales = Sale.objects.unscoped().filter(company=company, sales_rep=rep.user, sold_at__date__gte=period_start, sold_at__date__lte=period_end) \
                .aggregate(t=Sum("subtotal"))["t"] or ZERO
            inv = SalesInvoice.objects.unscoped().filter(company=company, sales_rep=rep.user, invoice_date__gte=period_start, invoice_date__lte=period_end,
                                                         reversal__isnull=True).aggregate(t=Sum("subtotal"))["t"] or ZERO
            rets = SaleReturn.objects.unscoped().filter(company=company, sale__sales_rep=rep.user, status="completed",
                                                        completed_at__date__gte=period_start, completed_at__date__lte=period_end).aggregate(t=Sum("subtotal"))["t"] or ZERO
            base = sales + inv
            net = max(base - rets, ZERO)
            amount = _q(net * rep.rate_percent / 100)
            if base == 0 and rets == 0:
                continue
            CommissionLine.objects.create(run=run, rep=rep.user, sales_base=base, returns_base=rets, rate_percent=rep.rate_percent, amount=amount)
            total += amount
        run.total = total
        run.save(update_fields=["total", "updated_at"])
        audit.record(action="sales.commission.calculated", actor=actor, obj=run, after={"reference": run.reference, "total": str(total)})
    return run


def submit_run(*, actor, run: CommissionRun) -> CommissionRun:
    rbac.require_perm(actor, MANAGE, run.company_id)
    with transaction.atomic():
        r = CommissionRun.objects.unscoped().select_for_update().select_related("company").get(pk=run.pk)
        if r.status != "draft":
            raise Conflict("Only a draft run can be sent for approval.", code="bad_state")
        if r.total <= 0:
            raise Conflict("There is no commission to approve in this run.", code="nothing_to_pay")
        _move(actor, r, "pending_approval", "sent for approval")
        approvals.submit(actor=actor, company=r.company, branch=None, doc_type=DOC_TYPE, doc_id=str(r.pk), amount=r.total, summary=f"{r.reference} commission {r.period_start} to {r.period_end}")
        r.refresh_from_db()
    return r


def on_approval(payload: dict, to: str) -> None:
    if payload.get("doc_type") != DOC_TYPE:
        return
    r = CommissionRun.objects.unscoped().select_for_update().filter(pk=payload.get("doc_id")).first()
    if r is None or r.status != "pending_approval":
        return
    actor = User.objects.filter(pk=payload["actor_id"]).first() if payload.get("actor_id") else None
    _move(actor, r, to, "approved" if to == "approved" else "not approved")


def post_run(*, actor, run: CommissionRun, entry_date=None) -> CommissionRun:
    rbac.require_perm(actor, POST, run.company_id)
    accts = CommissionAccounts.objects.unscoped().filter(company_id=run.company_id).first()
    if accts is None:
        raise Conflict("Set the commission accounts first.", code="commission_accounts_missing")
    with transaction.atomic():
        r = CommissionRun.objects.unscoped().select_for_update().select_related("company").get(pk=run.pk)
        if r.status != "approved":
            raise Conflict("Only an approved run can be posted.", code="not_approved")
        day = entry_date or r.period_end
        post_entry(actor=actor, company=r.company, branch=None, entry_date=day, source_type="commission_run", source_id=str(r.pk), memo=r.reference,
                   lines=[JLine(accts.expense_id, debit=r.total, description=r.reference), JLine(accts.payable_id, credit=r.total, description=r.reference)])
        r.posted_by, r.posted_on = actor, day
        _move(actor, r, "posted", "posted")
        audit.record(action="sales.commission.posted", actor=actor, obj=r, after={"total": str(r.total)})
    return r


def cancel_run(*, actor, run: CommissionRun, reason: str) -> CommissionRun:
    rbac.require_perm(actor, MANAGE, run.company_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required.", code="reason_required")
    with transaction.atomic():
        r = CommissionRun.objects.unscoped().select_for_update().get(pk=run.pk)
        if r.status != "draft":
            raise Conflict("Only a draft run can be cancelled.", code="bad_state")
        r.note = reason
        _move(actor, r, "cancelled", reason)
    return r


def runs_for(actor, company_id: int):
    rbac.require_perm(actor, VIEW, company_id)
    return CommissionRun.objects.unscoped().filter(company_id=company_id).order_by("-id").prefetch_related("lines")
