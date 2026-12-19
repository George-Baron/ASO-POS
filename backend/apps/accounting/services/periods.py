"""Fiscal periods. Posting is only possible into an open period; reopening needs its own permission and a reason."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction

from apps.accounting.models import FiscalPeriod, PeriodReopenRequest
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import approvals, audit, rbac
from apps.core.services.status_triggers import status_change

MANAGE = "accounting.period.manage"
REOPEN = "accounting.period.reopen"
REOPEN_DOC = "period_reopen"


def find_period(company_id: int, on: date) -> FiscalPeriod | None:
    return FiscalPeriod.objects.unscoped().filter(company_id=company_id, start_date__lte=on, end_date__gte=on).first()


def _create(actor, company: Company, name: str, start: date, end: date) -> FiscalPeriod:
    if end < start:
        raise ValidationFailure("A period cannot end before it starts.", code="bad_dates")
    if FiscalPeriod.objects.unscoped().filter(company=company, start_date__lte=end, end_date__gte=start).exists():
        raise Conflict("That period overlaps an existing one.", code="period_overlap")
    try:
        with transaction.atomic():
            p = FiscalPeriod.objects.unscoped().create(company=company, name=name.strip(), start_date=start, end_date=end)
            audit.record(action="accounting.period.created", actor=actor, obj=p, after=audit.snapshot(p))
    except IntegrityError as e:
        raise Conflict("A period with that name or start date already exists.", code="period_overlap") from e
    return p


def create_period(*, actor, company: Company, name: str, start: date, end: date) -> FiscalPeriod:
    rbac.require_perm(actor, MANAGE, company.pk)
    if not (name or "").strip():
        raise ValidationFailure("A period name is required.", code="name_required")
    with transaction.atomic():
        Company.objects.unscoped().select_for_update().get(pk=company.pk)  # serialise overlap checks
        return _create(actor, company, name, start, end)


def generate_fiscal_year(*, actor, company: Company, year: int) -> list[FiscalPeriod]:
    """Twelve monthly periods starting in the company's fiscal-year start month of ``year``."""
    rbac.require_perm(actor, MANAGE, company.pk)
    out = []
    with transaction.atomic():
        Company.objects.unscoped().select_for_update().get(pk=company.pk)
        y, m = year, company.fiscal_year_start_month
        for _ in range(12):
            last = calendar.monthrange(y, m)[1]
            out.append(_create(actor, company, f"{y}-{m:02d}", date(y, m, 1), date(y, m, last)))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def close_checks(period: FiscalPeriod) -> list[dict]:
    """What stops this period from closing: an earlier period still open, or a bank statement ending in it that is not reconciled."""
    from apps.accounting.models import BankStatement

    out = []
    for e in FiscalPeriod.objects.unscoped().filter(company_id=period.company_id, start_date__lt=period.start_date, status=FiscalPeriod.OPEN).order_by("start_date"):
        out.append({"code": "earlier_period_open", "message": f"Close {e.name} first; periods close in order."})
    for b in BankStatement.objects.unscoped().select_related("account").filter(
            company_id=period.company_id, status="open", period_end__gte=period.start_date, period_end__lte=period.end_date).order_by("period_end"):
        out.append({"code": "bank_unreconciled", "message": f"Bank statement {b.reference} ({b.account.code}) ends in this period and is not reconciled."})
    return out


def close_period(*, actor, period: FiscalPeriod) -> FiscalPeriod:
    rbac.require_perm(actor, MANAGE, period.company_id)
    with transaction.atomic():
        p = FiscalPeriod.objects.unscoped().select_for_update().get(pk=period.pk)
        if p.status == FiscalPeriod.CLOSED:
            raise Conflict("The period is already closed.", code="already_closed")
        if blockers := close_checks(p):
            raise Conflict(blockers[0]["message"], code=blockers[0]["code"], extra={"checks": blockers})
        p.status = FiscalPeriod.CLOSED
        with status_change(actor, 'period closed'):
            p.save(update_fields=["status", "updated_at"])
        audit.record(action="accounting.period.closed", actor=actor, obj=p, before={"status": "open"}, after={"status": "closed"})
    period.status = p.status
    return period


def request_reopen(*, actor, period: FiscalPeriod, reason: str) -> PeriodReopenRequest:
    """Ask to reopen a closed period. A different person approves it through the approval engine (document type ``period_reopen``)."""
    rbac.require_perm(actor, MANAGE, period.company_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to reopen a period.", code="reason_required")
    with transaction.atomic():
        p = FiscalPeriod.objects.unscoped().select_for_update().select_related("company").get(pk=period.pk)
        if p.status == FiscalPeriod.OPEN:
            raise Conflict("The period is already open.", code="already_open")
        if PeriodReopenRequest.objects.unscoped().filter(period=p, status__in=["pending", "approved"]).exists():
            raise Conflict("A reopen request for this period is already waiting.", code="request_exists")
        r = PeriodReopenRequest.objects.unscoped().create(company=p.company, period=p, reason=reason, requested_by=actor)
        approvals.submit(actor=actor, company=p.company, branch=None, doc_type=REOPEN_DOC, doc_id=str(r.pk), amount=Decimal(0), summary=f"Reopen {p.name}: {reason}"[:300])
        audit.record(action="accounting.period.reopen_requested", actor=actor, obj=p, extra={"reason": reason})
    return r


def on_reopen_approval(payload: dict, to: str) -> None:
    if payload.get("doc_type") != REOPEN_DOC:
        return
    r = PeriodReopenRequest.objects.unscoped().select_for_update().filter(pk=payload.get("doc_id"), status="pending").first()
    if r is not None:
        r.status = to
        r.save(update_fields=["status", "updated_at"])


def reopen_period(*, actor, period: FiscalPeriod, reason: str) -> FiscalPeriod:
    """Reopen a closed period against an approved request. The approval is used up: a second reopening needs a second approval."""
    rbac.require_perm(actor, REOPEN, period.company_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reopen a period.", code="reason_required")
    with transaction.atomic():
        p = FiscalPeriod.objects.unscoped().select_for_update().get(pk=period.pk)
        if p.status == FiscalPeriod.OPEN:
            raise Conflict("The period is already open.", code="already_open")
        req = PeriodReopenRequest.objects.unscoped().select_for_update().filter(period=p, status="approved").order_by("id").first()
        if req is None:
            raise Conflict("Reopening needs an approved request. Send one with the reason and have a different person approve it.", code="reopen_not_approved")
        req.status = "used"
        req.save(update_fields=["status", "updated_at"])
        p.status = FiscalPeriod.OPEN
        with status_change(actor, reason.strip()[:300]):
            p.save(update_fields=["status", "updated_at"])
        audit.record(action="accounting.period.reopened", actor=actor, obj=p, before={"status": "closed"},
                     after={"status": "open"}, extra={"reason": reason.strip()[:500], "request": req.pk})
    period.status = p.status
    return period
