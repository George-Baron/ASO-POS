"""Which ledger accounts manufacturing posts to."""

from __future__ import annotations

from django.db import transaction

from apps.accounting.models import Account
from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.manufacturing.models import ManufacturingAccounts

SETUP = "manufacturing.setup.manage"
ROLES = (("inventory", {"asset"}), ("wip", {"asset"}), ("conversion", {"expense", "liability", "asset"}))


def set_accounts(*, actor, company: Company, inventory: Account, wip: Account, conversion: Account) -> ManufacturingAccounts:
    rbac.require_perm(actor, SETUP, company.pk)
    chosen = {"inventory": inventory, "wip": wip, "conversion": conversion}
    for role, kinds in ROLES:
        a = chosen[role]
        if a is None or a.company_id != company.pk:
            raise ValidationFailure(f"{role}: unknown account.", code="unknown_account")
        if a.type not in kinds:
            raise ValidationFailure(f"{role} must be a {' or '.join(sorted(kinds))} account.", code="account_type_mismatch")
        if not a.is_postable or not a.is_active:
            raise ValidationFailure(f"{role}: account {a.code} cannot be posted to.", code="account_not_postable")
    if len({a.pk for a in chosen.values()}) != 3:
        raise ValidationFailure("Inventory, work in progress and conversion must be three different accounts.", code="accounts_must_differ")
    with transaction.atomic():
        row = ManufacturingAccounts.objects.unscoped().filter(company=company).first()
        before = audit.snapshot(row) if row else None
        row = row or ManufacturingAccounts(company=company)
        row.inventory, row.wip, row.conversion = inventory, wip, conversion
        row.save()
        audit.record(action="manufacturing.accounts.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row
