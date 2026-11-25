from __future__ import annotations

from django.db import transaction

from apps.accounting.models import Account
from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.purchasing.models import PurchasingAccounts

SETUP = "purchasing.setup.manage"


def set_purchasing_accounts(*, actor, company: Company, inventory: Account, grni: Account) -> PurchasingAccounts:
    rbac.require_perm(actor, SETUP, company.pk)
    for role, a, kind in (("inventory", inventory, "asset"), ("grni", grni, "liability")):
        if a.company_id != company.pk:
            raise ValidationFailure(f"{role}: account belongs to a different company.", code="account_company_mismatch")
        if a.type != kind:
            raise ValidationFailure(f"{role} must be a {kind} account.", code="account_type_mismatch")
        if not a.is_postable or not a.is_active:
            raise ValidationFailure(f"{role}: account {a.code} cannot be posted to.", code="account_not_postable")
    with transaction.atomic():
        row = PurchasingAccounts.objects.unscoped().filter(company=company).first()
        before = audit.snapshot(row) if row else None
        row = row or PurchasingAccounts(company=company)
        row.inventory, row.grni = inventory, grni
        row.save()
        audit.record(action="purchasing.accounts.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row
