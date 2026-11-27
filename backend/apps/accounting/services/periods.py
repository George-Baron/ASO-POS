"""Fiscal periods. Posting is only possible into an open period; reopening needs its own permission and a reason."""

from __future__ import annotations

import calendar
from datetime import date

from django.db import IntegrityError, transaction

from apps.accounting.models import FiscalPeriod
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac

MANAGE = "accounting.period.manage"
REOPEN = "accounting.period.reopen"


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
        p.save(update_fields=["status", "updated_at"])
        audit.record(action="accounting.period.closed", actor=actor, obj=p, before={"status": "open"}, after={"status": "closed"})
    period.status = p.status
    return period


def reopen_period(*, actor, period: FiscalPeriod, reason: str) -> FiscalPeriod:
    rbac.require_perm(actor, REOPEN, period.company_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reopen a period.", code="reason_required")
    with transaction.atomic():
        p = FiscalPeriod.objects.unscoped().select_for_update().get(pk=period.pk)
        if p.status == FiscalPeriod.OPEN:
            raise Conflict("The period is already open.", code="already_open")
        p.status = FiscalPeriod.OPEN
        p.save(update_fields=["status", "updated_at"])
        audit.record(action="accounting.period.reopened", actor=actor, obj=p, before={"status": "closed"},
                     after={"status": "open"}, extra={"reason": reason.strip()[:500]})
    period.status = p.status
    return period
