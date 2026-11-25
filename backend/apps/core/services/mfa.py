"""TOTP multi-factor authentication with encrypted secrets, single-use recovery codes and replay protection."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import transaction

from apps.core.exceptions import AuthFailure, ValidationFailure
from apps.core.models import User

from . import audit, rbac

RECOVERY_CODE_COUNT = 10


def _fernet() -> Fernet:
    return Fernet(settings.MFA_ENCRYPTION_KEY.encode())


def _encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def _decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:  # key rotated or data corrupted
        raise ValidationFailure("MFA secret cannot be decrypted; contact an administrator.") from exc


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().lower().replace("-", "").encode()).hexdigest()


def _verify_totp(secret: str, code: str, last_used_step: int) -> int | None:
    """Return the matched time step (to store for replay protection) or None."""
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    totp = pyotp.TOTP(secret)
    now_step = int(time.time() // totp.interval)
    for step in (now_step - 1, now_step, now_step + 1):
        if step <= last_used_step:
            continue
        if hmac.compare_digest(totp.at(step * totp.interval), code):
            return step
    return None


def begin_enrolment(*, user: User) -> dict:
    if user.mfa_enabled:
        raise ValidationFailure("MFA is already enabled.")
    secret = pyotp.random_base32()
    user.mfa_pending_secret_encrypted = _encrypt(secret)
    user.save(update_fields=["mfa_pending_secret_encrypted", "updated_at"])
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=settings.MFA_ISSUER)
    return {"secret": secret, "otpauth_uri": uri}


@transaction.atomic
def confirm_enrolment(*, user: User, code: str) -> list[str]:
    """Verify the first code, enable MFA and return recovery codes (shown once)."""
    if user.mfa_enabled or not user.mfa_pending_secret_encrypted:
        raise ValidationFailure("No MFA enrolment in progress.")
    secret = _decrypt(user.mfa_pending_secret_encrypted)
    step = _verify_totp(secret, code, user.mfa_last_used_step)
    if step is None:
        raise ValidationFailure("Invalid code.", code="invalid_otp")
    recovery = [f"{secrets.token_hex(3)}-{secrets.token_hex(3)}" for _ in range(RECOVERY_CODE_COUNT)]
    user.mfa_secret_encrypted = user.mfa_pending_secret_encrypted
    user.mfa_pending_secret_encrypted = ""
    user.mfa_enabled = True
    user.mfa_last_used_step = step
    user.mfa_recovery_hashes = [_hash_code(c) for c in recovery]
    user.save()
    audit.record(action="auth.mfa_enabled", actor=user, object_type="core.user", object_id=str(user.pk))
    return recovery


def verify_login_factor(*, user: User, otp: str = "", recovery_code: str = "") -> bool:
    """Check a TOTP code or a recovery code at login; mutates replay/recovery state on success."""
    if not user.mfa_enabled:
        return True
    if otp:
        step = _verify_totp(_decrypt(user.mfa_secret_encrypted), otp, user.mfa_last_used_step)
        if step is None:
            return False
        user.mfa_last_used_step = step
        user.save(update_fields=["mfa_last_used_step"])
        return True
    if recovery_code:
        digest = _hash_code(recovery_code)
        for stored in user.mfa_recovery_hashes:
            if hmac.compare_digest(stored, digest):
                user.mfa_recovery_hashes = [h for h in user.mfa_recovery_hashes if h != stored]
                user.save(update_fields=["mfa_recovery_hashes"])
                audit.record(action="auth.recovery_code_used", actor=user, object_type="core.user", object_id=str(user.pk))
                return True
    return False


@transaction.atomic
def disable(*, user: User, password: str) -> None:
    if not user.check_password(password):
        raise AuthFailure("Password is incorrect.")
    if rbac.user_requires_mfa(user):
        raise ValidationFailure("MFA is required by one of your roles and cannot be disabled.", code="mfa_required_by_role")
    user.mfa_enabled = False
    user.mfa_secret_encrypted = ""
    user.mfa_recovery_hashes = []
    user.save()
    audit.record(action="auth.mfa_disabled", actor=user, object_type="core.user", object_id=str(user.pk))
