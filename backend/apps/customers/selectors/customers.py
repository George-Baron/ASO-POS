from __future__ import annotations

from django.db.models import Q, QuerySet

from apps.core.services import rbac
from apps.customers.models import Customer
from apps.customers.models.phone import normalise_phone

VIEW = "customers.customer.view"


def list_customers(user, company_id: int, *, q: str = "") -> QuerySet:
    rbac.require_company_perm(user, VIEW, company_id)
    qs = Customer.objects.for_user(user).filter(company_id=company_id).select_related("loyalty_account")
    q = (q or "").strip()
    if q:
        cond = Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q)
        digits = "".join(ch for ch in q if ch.isdigit())
        if len(digits) >= 4:
            cond |= Q(phone_normalised__contains=digits.lstrip("0"))
        qs = qs.filter(cond)
    return qs.order_by("name", "pk")


def find_by_phone(user, company_id: int, phone: str) -> Customer | None:
    """The existing customer with this number (any format), or None. Lets a till warn before creating a duplicate."""
    rbac.require_company_perm(user, VIEW, company_id)
    n = normalise_phone(phone)
    if n is None:
        return None
    return Customer.objects.for_user(user).filter(company_id=company_id, phone_normalised=n).first()
