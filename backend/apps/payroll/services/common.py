from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from apps.accounting.models import Account
from apps.core.exceptions import ValidationFailure

FOUR, ZERO, HUNDRED = Decimal("0.0001"), Decimal(0), Decimal(100)


def q4(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def num(value, label: str, *, low=ZERO, high=None, code="bad_number") -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d < low or (high is not None and d > high) or d != q4(d):
        hi = f" and at most {high}" if high is not None else ""
        raise ValidationFailure(f"{label} must be at least {low}{hi}, with at most 4 decimals.", code=code)
    return d


def account(company_id: int, pk, role: str, kinds: set[str]) -> Account:
    a = Account.objects.unscoped().filter(pk=pk, company_id=company_id).first() if pk else None
    if a is None:
        raise ValidationFailure(f"{role}: unknown account.", code="unknown_account")
    if a.type not in kinds:
        raise ValidationFailure(f"{role} must be a {' or '.join(sorted(kinds))} account.", code="account_type_mismatch")
    if not a.is_postable or not a.is_active:
        raise ValidationFailure(f"{role}: account {a.code} cannot be posted to.", code="account_not_postable")
    return a
