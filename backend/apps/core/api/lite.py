"""Small helpers the staff endpoints of the newer modules share: find the company, branch or row the caller may use."""
from __future__ import annotations

from apps.core.exceptions import NotFound, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import rbac


def company_of(request, value, perm: str, *, any_branch: bool = False) -> Company:
    c = Company.objects.for_user(request.user).filter(pk=value).first() if str(value).isdigit() else None
    if c is None:
        raise ValidationFailure("Unknown company.", code="unknown_company")
    (rbac.require_company_perm if any_branch else rbac.require_perm)(request.user, perm, c.pk)
    return c


def branch_of(company: Company, pk) -> Branch | None:
    if not pk:
        return None
    b = Branch.objects.unscoped().filter(pk=pk, company=company).first()
    if b is None:
        raise ValidationFailure("Unknown branch.", code="bad_branch")
    return b


def row_of(request, model, pk, what: str):
    row = model.objects.unscoped().filter(pk=pk, company__in=Company.objects.for_user(request.user)).first()
    if row is None:
        raise NotFound(f"Unknown {what}.")
    return row
