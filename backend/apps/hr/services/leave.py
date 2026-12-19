"""Leave: types and entitlements the company types in; requests go through the approval engine, so whoever asked never approves."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import approvals, audit, rbac
from apps.hr.models import LeaveRequest, LeaveType
from apps.payroll.models import Employee

MANAGE, REQUEST = "hr.leave.manage", "hr.leave.request"
DOC = "leave_request"


def save_type(*, actor, company: Company, name: str, days_per_year, is_paid=True, leave_type: LeaveType | None = None, is_active=True) -> LeaveType:
    rbac.require_perm(actor, MANAGE, company.pk)
    try:
        days = Decimal(str(days_per_year))
    except InvalidOperation:
        raise ValidationFailure("Days per year must be a number.", code="bad_number") from None
    if not (name or "").strip() or not days.is_finite() or days < 0:
        raise ValidationFailure("A leave type needs a name and days per year (zero or more).", code="bad_leave_type")
    try:
        with transaction.atomic():
            if leave_type is None:
                lt = LeaveType.objects.unscoped().create(company=company, name=name.strip()[:80], days_per_year=days, is_paid=is_paid)
                audit.record(action="hr.leavetype.created", actor=actor, obj=lt)
            else:
                lt = leave_type
                lt.name, lt.days_per_year, lt.is_paid, lt.is_active = name.strip()[:80], days, is_paid, is_active
                lt.save()
                audit.record(action="hr.leavetype.updated", actor=actor, obj=lt)
    except IntegrityError:
        raise Conflict("A leave type with that name exists.", code="duplicate_name") from None
    return lt


def balance(employee: Employee, leave_type: LeaveType, year: int) -> dict:
    rows = LeaveRequest.objects.unscoped().filter(employee=employee, leave_type=leave_type, start_date__year=year)
    used = rows.filter(status="approved").aggregate(t=Sum("days"))["t"] or Decimal(0)
    pending = rows.filter(status="pending").aggregate(t=Sum("days"))["t"] or Decimal(0)
    two = Decimal("0.01")
    ent = Decimal(leave_type.days_per_year)
    return {"entitled": f"{ent.quantize(two):f}", "used": f"{used.quantize(two):f}", "pending": f"{pending.quantize(two):f}", "remaining": f"{(ent - used - pending).quantize(two):f}"}


def request_leave(*, actor, employee: Employee, leave_type: LeaveType, start_date: date, end_date: date, days, reason: str = "") -> LeaveRequest:
    rbac.require_perm(actor, REQUEST, employee.company_id, employee.branch_id)
    if leave_type.company_id != employee.company_id or not leave_type.is_active:
        raise ValidationFailure("Choose an active leave type of this company.", code="bad_leave_type")
    try:
        d = Decimal(str(days))
    except InvalidOperation:
        raise ValidationFailure("Days must be a number.", code="bad_number") from None
    span = (end_date - start_date).days + 1
    if end_date < start_date or not d.is_finite() or d <= 0 or d > span:
        raise ValidationFailure("Check the dates and the number of days (it cannot be more than the days from start to end).", code="bad_dates")
    with transaction.atomic():
        Employee.objects.unscoped().select_for_update().get(pk=employee.pk)  # serialise one person's requests so the balance test is exact
        if LeaveRequest.objects.unscoped().filter(employee=employee, status__in=["pending", "approved"], start_date__lte=end_date, end_date__gte=start_date).exists():
            raise Conflict("This overlaps leave already asked for or approved.", code="leave_overlap")
        b = balance(employee, leave_type, start_date.year)
        if d > Decimal(b["remaining"]):
            raise Conflict(f"Only {b['remaining']} days of {leave_type.name} are left this year.", code="leave_balance_exceeded", extra=b)
        r = LeaveRequest.objects.unscoped().create(company_id=employee.company_id, branch_id=employee.branch_id, employee=employee, leave_type=leave_type, start_date=start_date,
                                                    end_date=end_date, days=d, reason=reason[:500], requested_by=actor)
        approvals.submit(actor=actor, company=employee.company, branch=employee.branch, doc_type=DOC, doc_id=str(r.pk), amount=d,
                         summary=f"{employee.full_name}: {leave_type.name}, {d:f} day(s) from {start_date}")
        audit.record(action="hr.leave.requested", actor=actor, obj=r)
    return r


def cancel_leave(*, actor, request: LeaveRequest) -> LeaveRequest:
    rbac.require_perm(actor, REQUEST, request.company_id, request.branch_id)
    with transaction.atomic():
        r = LeaveRequest.objects.unscoped().select_for_update().get(pk=request.pk)
        if r.status not in ("pending", "approved"):
            raise Conflict("This request is already closed.", code="bad_state")
        r.status = "cancelled"
        r.save(update_fields=["status", "updated_at"])
        audit.record(action="hr.leave.cancelled", actor=actor, obj=r)
    return r


def on_approval(payload: dict, to: str) -> None:
    if payload.get("doc_type") != DOC:
        return
    r = LeaveRequest.objects.unscoped().select_for_update().filter(pk=payload.get("doc_id"), status="pending").first()
    if r is not None:
        r.status = to
        r.save(update_fields=["status", "updated_at"])
