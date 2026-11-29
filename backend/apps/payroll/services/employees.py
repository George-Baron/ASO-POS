from __future__ import annotations

from datetime import date

from django.db import IntegrityError, transaction

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac
from apps.payroll.models import Employee, EmployeeComponentAmount
from apps.payroll.services.common import num

MANAGE = "payroll.employee.manage"
TEXT = ("department", "job_title", "phone", "bank_name", "bank_account")


def _amounts(items: dict | None) -> dict[str, str]:
    return {str(k).strip().upper(): num(v, f"Amount for {k}") for k, v in (items or {}).items()}


def create_employee(*, actor, company: Company, branch: Branch, code: str, full_name: str, start_date: date, monthly_basic, component_amounts: dict | None = None, **text) -> Employee:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    code, full_name = (code or "").strip().upper(), (full_name or "").strip()
    if not code or not full_name:
        raise ValidationFailure("An employee needs a code and a name.", code="name_required")
    basic = num(monthly_basic, "Monthly basic pay")
    try:
        with transaction.atomic():
            e = Employee.objects.unscoped().create(company=company, branch=branch, code=code, full_name=full_name, start_date=start_date, monthly_basic=basic,
                                                   **{k: (text.get(k) or "").strip() for k in TEXT})
            EmployeeComponentAmount.objects.unscoped().bulk_create([EmployeeComponentAmount(employee=e, code=c, amount=a) for c, a in _amounts(component_amounts).items()])
            audit.record(action="payroll.employee.created", actor=actor, obj=e, after={"code": code})
    except IntegrityError:
        raise Conflict("An employee with that code already exists.", code="duplicate_code") from None
    return e


def update_employee(*, actor, employee: Employee, component_amounts: dict | None = None, **fields) -> Employee:
    """Pay changes apply to pay runs calculated afterwards; a posted run keeps what it paid."""
    rbac.require_perm(actor, MANAGE, employee.company_id, employee.branch_id)
    with transaction.atomic():
        e = Employee.objects.unscoped().select_for_update().get(pk=employee.pk)
        before = audit.snapshot(e)
        if "full_name" in fields:
            if not fields["full_name"].strip():
                raise ValidationFailure("An employee needs a name.", code="name_required")
            e.full_name = fields["full_name"].strip()
        for k in TEXT:
            if k in fields:
                setattr(e, k, (fields[k] or "").strip())
        if "monthly_basic" in fields:
            e.monthly_basic = num(fields["monthly_basic"], "Monthly basic pay")
        for k in ("start_date", "end_date", "is_active"):
            if k in fields:
                setattr(e, k, fields[k])
        if e.end_date and e.end_date < e.start_date:
            raise ValidationFailure("The end date is before the start date.", code="bad_dates")
        e.save()
        if component_amounts is not None:
            EmployeeComponentAmount.objects.unscoped().filter(employee=e).delete()
            EmployeeComponentAmount.objects.unscoped().bulk_create([EmployeeComponentAmount(employee=e, code=c, amount=a) for c, a in _amounts(component_amounts).items()])
        audit.record(action="payroll.employee.updated", actor=actor, obj=e, before=before, after=audit.snapshot(e))
    return e
