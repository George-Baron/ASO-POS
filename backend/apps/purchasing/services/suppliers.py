from __future__ import annotations

from django.db import IntegrityError, transaction

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.purchasing.models import Supplier

MANAGE = "purchasing.supplier.manage"
EDITABLE = {"name", "phone", "email", "address", "payment_terms_days"}


def create_supplier(*, actor, company: Company, code: str, name: str, phone: str = "", email: str = "", address: str = "",
                    payment_terms_days: int = 0) -> Supplier:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code:
        raise ValidationFailure("A supplier needs a code.", code="code_required")
    if not name:
        raise ValidationFailure("A supplier needs a name.", code="name_required")
    try:
        with transaction.atomic():
            s = Supplier.objects.unscoped().create(company=company, code=code[:30], name=name[:200], phone=phone.strip()[:40],
                                                   email=email.strip()[:254], address=address.strip()[:300],
                                                   payment_terms_days=max(0, int(payment_terms_days or 0)))
            audit.record(action="purchasing.supplier.created", actor=actor, obj=s, company_id=company.pk, after=audit.snapshot(s))
    except IntegrityError:
        raise Conflict(f"A supplier with code {code} already exists.", code="duplicate_code") from None
    return s


def update_supplier(*, actor, supplier: Supplier, **fields) -> Supplier:
    rbac.require_company_perm(actor, MANAGE, supplier.company_id)
    bad = set(fields) - EDITABLE
    if bad:
        raise ValidationFailure(f"Cannot change: {', '.join(sorted(bad))}.", code="field_not_editable")
    if "name" in fields and not str(fields["name"]).strip():
        raise ValidationFailure("A supplier needs a name.", code="name_required")
    with transaction.atomic():
        before = audit.snapshot(supplier)
        for k, v in fields.items():
            setattr(supplier, k, v.strip() if isinstance(v, str) else v)
        supplier.save()
        audit.record(action="purchasing.supplier.updated", actor=actor, obj=supplier, before=before, after=audit.snapshot(supplier))
    return supplier


def set_active(*, actor, supplier: Supplier, active: bool) -> Supplier:
    rbac.require_company_perm(actor, MANAGE, supplier.company_id)
    with transaction.atomic():
        before = audit.snapshot(supplier)
        supplier.is_active = bool(active)
        supplier.save(update_fields=["is_active", "updated_at"])
        audit.record(action="purchasing.supplier.activated" if active else "purchasing.supplier.deactivated", actor=actor,
                     obj=supplier, before=before, after=audit.snapshot(supplier))
    return supplier
