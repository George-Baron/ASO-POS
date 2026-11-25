"""Cashier PINs for tills. A manager (``sales.device.manage``) enrols a cashier; the till downloads a roster of PIN
verifiers so a cashier can sign in with no internet for up to seven days, and online sign-in is locked after repeated
wrong tries. Uploaded sales may only name an enrolled cashier."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import PBKDF2PasswordHasher
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import get_random_string

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import User
from apps.core.services import audit, rbac
from apps.sales.models import CashierPin, Device
from apps.sales.services.devices import DeviceCredential

MANAGE, SELL = "sales.device.manage", "sales.sale.create"
MAX_FAILURES = 5
LOCK_FOR = timedelta(minutes=15)
OFFLINE_LOGIN_DAYS = 7  # decided: a till may sign cashiers in offline for 7 days after its last roster download
# PBKDF2 on purpose, whatever the site-wide password hasher: the till checks this hash itself with the browser's WebCrypto,
# which cannot do Argon2. A 4-8 digit PIN is weak against anyone who steals the till's stored roster; see KNOWN-GAPS.
_HASHER = PBKDF2PasswordHasher()


def _encode(pin: str) -> str:
    return _HASHER.encode(pin, get_random_string(16), iterations=getattr(settings, "CASHIER_PIN_ITERATIONS", 600_000))


def _matches(pin: str, encoded: str) -> bool:
    return _HASHER.verify(pin, encoded)


_DUMMY = _encode("000000")  # so an unenrolled user takes as long to check as an enrolled one


def _check_format(pin) -> str:
    pin = pin if isinstance(pin, str) else ""
    if not (pin.isascii() and pin.isdigit() and 4 <= len(pin) <= 8):
        raise ValidationFailure("A PIN is 4 to 8 digits.", code="bad_pin")
    if len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210":
        raise ValidationFailure("That PIN is too easy to guess. Avoid repeated or running digits.", code="bad_pin")
    return pin


def set_pin(*, actor, company, user: User, pin: str) -> CashierPin:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    pin = _check_format(pin)
    with transaction.atomic():
        row, created = CashierPin.objects.unscoped().update_or_create(
            company=company, user=user, defaults={"pin_hash": _encode(pin), "failed_attempts": 0, "locked_until": None,
                                                  "set_by": actor})
        audit.record(action="sales.cashier_pin.set", actor=actor, obj=row, company_id=company.pk,
                     after={"user_id": user.pk, "first_time": created})
    return row


def remove_pin(*, actor, company, user: User) -> None:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    with transaction.atomic():
        row = CashierPin.objects.unscoped().filter(company=company, user=user).first()
        if row is None:
            return
        row.delete()
        audit.record(action="sales.cashier_pin.removed", actor=actor, company_id=company.pk, after={"user_id": user.pk})


def verify_pin(company_id: int, user_id: int, pin: str) -> bool:
    """True/False for a right/wrong PIN. Raises ``pin_locked`` while locked, even for the right PIN."""
    pin = pin if isinstance(pin, str) else ""
    now = timezone.now()
    with transaction.atomic():
        row = CashierPin.objects.unscoped().select_for_update().filter(company_id=company_id, user_id=user_id).first()
        if row is None:
            _matches(pin, _DUMMY)
            return False
        if row.locked_until and row.locked_until > now:
            raise Conflict("Too many wrong PINs. Try again in a few minutes or ask a manager to reset it.", code="pin_locked")
        if row.locked_until:  # an expired lock starts a fresh count
            row.failed_attempts, row.locked_until = 0, None
        if _matches(pin, row.pin_hash):
            row.failed_attempts, row.locked_until = 0, None
            row.save(update_fields=["failed_attempts", "locked_until", "updated_at"])
            return True
        row.failed_attempts += 1
        if row.failed_attempts >= MAX_FAILURES:
            row.locked_until = now + LOCK_FOR
            audit.record(action="sales.cashier_pin.locked", actor=None, obj=row, company_id=company_id,
                         after={"user_id": user_id})
        row.save(update_fields=["failed_attempts", "locked_until", "updated_at"])
        return False


def is_enrolled(company_id: int, user_id: int) -> bool:
    return CashierPin.objects.unscoped().filter(company_id=company_id, user_id=user_id).exists()


def roster(cred: DeviceCredential) -> dict:
    """What a till stores to sign cashiers in offline: enrolled, active users who may sell at its branch."""
    d: Device = cred.device
    rows = CashierPin.objects.unscoped().filter(company_id=d.company_id, user__is_active=True).select_related("user").order_by("user_id")
    out = [{"id": r.user_id, "name": r.user.full_name, "pin_hash": r.pin_hash} for r in rows
           if rbac.has_perm(r.user, SELL, d.company_id, d.branch_id)]
    from apps.sales.models import SalesSettings
    from apps.sales.services.sales import max_discount_percent, vat_rule
    cfg = SalesSettings.objects.unscoped().filter(company_id=d.company_id).first()
    return {"cashiers": out, "valid_until": timezone.now() + timedelta(days=OFFLINE_LOGIN_DAYS),
            "max_discount_percent": str(max_discount_percent(d.company_id)),
            "vat": {"enabled": vat_rule(d.company_id)[0], "rate": str(vat_rule(d.company_id)[1])},
            "receipt": {"company_name": d.company.name, "branch_name": d.branch.name, "currency": d.company.base_currency,
                        "header": cfg.receipt_header if cfg else "", "footer": cfg.receipt_footer if cfg else ""}}
