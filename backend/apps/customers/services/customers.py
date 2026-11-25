"""Customers: create/update with phone normalisation and a duplicate check. Each customer gets exactly one loyalty account."""

from __future__ import annotations

from django.db import IntegrityError, transaction

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.customers.models import Customer, LoyaltyAccount
from apps.customers.models.phone import normalise_phone

CREATE, UPDATE = "customers.customer.create", "customers.customer.update"
EDITABLE = {"name", "phone", "email", "is_active"}


def _duplicate(company_id: int, normalised: str, exclude_pk: int | None = None) -> Conflict | None:
    qs = Customer.objects.unscoped().filter(company_id=company_id, phone_normalised=normalised)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    ex = qs.first()
    if ex is None:
        return None
    return Conflict(f"A customer with this phone number already exists: {ex.name}.", code="duplicate_phone",
                    extra={"customer_id": ex.pk, "customer_name": ex.name})


def create_customer(*, actor, company: Company, name: str, phone: str = "", email: str = "") -> Customer:
    rbac.require_company_perm(actor, CREATE, company.pk)
    name = (name or "").strip()
    if not name:
        raise ValidationFailure("A customer name is required.", code="name_required")
    normalised = normalise_phone(phone)
    if normalised and (dup := _duplicate(company.pk, normalised)):
        raise dup
    try:
        with transaction.atomic():
            c = Customer.objects.unscoped().create(company=company, name=name[:200], phone=(phone or "").strip(),
                                                   phone_normalised=normalised, email=(email or "").strip(), created_by=actor)
            LoyaltyAccount.objects.unscoped().create(company=company, customer=c)
            audit.record(action="customers.customer.created", actor=actor, obj=c, after=audit.snapshot(c))
    except IntegrityError as e:
        if normalised and "uniq_customer_phone_per_company" in str(e) and (dup := _duplicate(company.pk, normalised)):
            raise dup from e
        raise
    return c


def update_customer(*, actor, customer: Customer, **fields) -> Customer:
    rbac.require_company_perm(actor, UPDATE, customer.company_id)
    bad = set(fields) - EDITABLE
    if bad:
        raise ValidationFailure(f"Cannot change: {', '.join(sorted(bad))}.", code="immutable_field")
    if "name" in fields and not (fields["name"] or "").strip():
        raise ValidationFailure("A customer name is required.", code="name_required")
    try:
        with transaction.atomic():
            c = Customer.objects.unscoped().select_for_update().get(pk=customer.pk)
            before = audit.snapshot(c)
            if "phone" in fields:
                normalised = normalise_phone(fields["phone"])
                if normalised and (dup := _duplicate(c.company_id, normalised, exclude_pk=c.pk)):
                    raise dup
                c.phone, c.phone_normalised = (fields["phone"] or "").strip(), normalised
            for k in ("name", "email", "is_active"):
                if k in fields:
                    setattr(c, k, fields[k].strip() if isinstance(fields[k], str) else fields[k])
            c.save()
            audit.record(action="customers.customer.updated", actor=actor, obj=c, before=before, after=audit.snapshot(c))
    except IntegrityError as e:
        if "uniq_customer_phone_per_company" in str(e):
            raise Conflict("A customer with this phone number already exists.", code="duplicate_phone") from e
        raise
    return c
