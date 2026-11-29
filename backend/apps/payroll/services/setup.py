from __future__ import annotations

from django.db import transaction

from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.payroll.models import PayrollAccounts
from apps.payroll.services.common import account

SETUP = "payroll.setup.manage"


def set_accounts(*, actor, company: Company, net_pay_payable_id: int, tax_payable_id: int) -> PayrollAccounts:
    rbac.require_perm(actor, SETUP, company.pk)
    net = account(company.pk, net_pay_payable_id, "Net pay payable", {"liability"})
    tax = account(company.pk, tax_payable_id, "Income tax payable", {"liability"})
    with transaction.atomic():
        row = PayrollAccounts.objects.unscoped().filter(company=company).first()
        before = audit.snapshot(row) if row else None
        row = row or PayrollAccounts(company=company)
        row.net_pay_payable, row.tax_payable = net, tax
        row.save()
        audit.record(action="payroll.accounts.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row
