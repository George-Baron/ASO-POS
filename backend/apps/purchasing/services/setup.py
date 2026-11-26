from __future__ import annotations

from django.db import transaction

from apps.accounting.models import Account
from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.purchasing.models import PurchasingAccounts

SETUP = "purchasing.setup.manage"


def set_purchasing_accounts(*, actor, company: Company, inventory: Account, grni: Account, payable: Account | None = None,
                            price_variance: Account | None = None) -> PurchasingAccounts:
    rbac.require_perm(actor, SETUP, company.pk)
    checks = [("inventory", inventory, "asset"), ("grni", grni, "liability")]
    if payable is not None:
        checks.append(("payable", payable, "liability"))
    if price_variance is not None:
        checks.append(("price_variance", price_variance, "expense"))
    for role, a, kind in checks:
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
        row.inventory, row.grni, row.payable, row.price_variance = inventory, grni, payable, price_variance
        row.save()
        audit.record(action="purchasing.accounts.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row
