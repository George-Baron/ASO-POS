"""First-run setup: default roles, and the first organisation, company and platform administrator."""

from __future__ import annotations

from django.db import transaction

from apps.core.models import Company, Organisation, Role, RoleAssignment, User

from . import audit

VIEW_ALL = [
    "core.company.view", "core.branch.view", "core.warehouse.view", "core.location.view",
    "core.approval.view", "core.numbering.view",
]

DEFAULT_ROLES = {
    "Owner": {
        "description": "Full access within the assigned company. MFA required.",
        "permissions": ["*"],
        "requires_mfa": True,
    },
    "Branch Manager": {
        "description": "Runs a branch: warehouses, locations, approvals and user administration for the branch.",
        "permissions": VIEW_ALL + [
            "core.warehouse.manage", "core.location.manage", "core.approval.create", "core.approval.decide",
            "core.user.view", "core.user.invite", "core.assignment.view", "core.assignment.manage",
            "sales.sale.void",
        ],
        "requires_mfa": False,
    },
    "Approver": {
        "description": "Approves requests; cannot create master data.",
        "permissions": VIEW_ALL + ["core.approval.decide"],
        "requires_mfa": False,
    },
    "Clerk": {
        "description": "Submits documents for approval; read-only master data.",
        "permissions": VIEW_ALL + ["core.approval.create"],
        "requires_mfa": False,
    },
    "Auditor": {
        "description": "Read-only access including the audit trail. MFA required.",
        "permissions": VIEW_ALL + [
            "core.audit.view", "core.user.view", "core.assignment.view", "core.role.view",
            "core.approvalpolicy.view",
        ],
        "requires_mfa": True,
    },
    # Pricing roles (doc 15 §5): editable defaults only. The role and approval-level review is deferred, so nothing here is fixed.
    "Pricing Administrator": {
        "description": "Maintains price levels, draft price lists, standard costs and pricing settings.",
        "permissions": VIEW_ALL + ["inventory.pricing.view", "inventory.pricing.manage", "core.approval.create"],
        "requires_mfa": False,
    },
    "Purchasing Manager": {
        "description": "Sees prices and costs when buying; does not change prices.",
        "permissions": VIEW_ALL + ["inventory.pricing.view"],
        "requires_mfa": False,
    },
    "Sales Manager": {
        "description": "Sees prices and approves price changes within the approval policy.",
        "permissions": VIEW_ALL + ["inventory.pricing.view", "core.approval.decide", "sales.sale.void",
                                   "sales.quote.view", "sales.quote.manage", "sales.order.view", "sales.order.manage",
                                   "sales.web.view", "sales.web.manage"],
        "requires_mfa": False,
    },
    "Finance Manager": {
        "description": "Approves price changes, publishes approved price lists, and enters and pays supplier bills.",
        "permissions": VIEW_ALL + ["inventory.pricing.view", "inventory.pricing.publish", "core.approval.decide",
                                   "purchasing.supplier.view", "purchasing.receipt.view", "purchasing.bill.view", "purchasing.bill.create",
                                   "purchasing.payment.create",
                                   "sales.invoice.view", "sales.invoice.create", "sales.invoice.reverse", "sales.receipt.create", "sales.receipt.reverse",
                                   "accounting.bank.view", "accounting.bank.reconcile", "accounting.journal.post"],
        "requires_mfa": True,
    },
    "Managing Director": {
        "description": "Approves price changes and publishes or withdraws price lists.",
        "permissions": VIEW_ALL + ["inventory.pricing.view", "inventory.pricing.publish", "core.approval.decide"],
        "requires_mfa": True,
    },
}


@transaction.atomic
def seed_default_roles() -> dict[str, Role]:
    out = {}
    for name, spec in DEFAULT_ROLES.items():
        role, _ = Role.objects.update_or_create(name=name, defaults={**spec, "is_system": True})
        out[name] = role
    return out


@transaction.atomic
def bootstrap_organisation(
    *, organisation: str, company_code: str, company_name: str, admin_email: str, admin_password: str,
    base_currency: str = "NGN",
) -> User:
    roles = seed_default_roles()
    org, _ = Organisation.objects.unscoped().get_or_create(name=organisation)
    company, _ = Company.objects.unscoped().get_or_create(
        code=company_code, defaults={"organisation": org, "name": company_name, "base_currency": base_currency}
    )
    user = User.objects.filter(email__iexact=admin_email).first()
    if user is None:
        user = User.objects.create_user(admin_email, admin_password, is_superuser=True, full_name="Platform Admin")
        audit.record(action="user.bootstrap", actor=user, obj=user, after=audit.snapshot(user))
    RoleAssignment.objects.unscoped().get_or_create(user=user, role=roles["Owner"], company=company, branch=None)
    audit.record(action="company.bootstrap", actor=user, obj=company, after=audit.snapshot(company))
    return user
