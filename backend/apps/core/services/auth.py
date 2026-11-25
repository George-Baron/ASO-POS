"""Login with lockout, MFA, session tracking, revocation and password change."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.core.context import get_context
from apps.core.exceptions import AccountLocked, AuthFailure, MfaRequired, ValidationFailure
from apps.core.models import User, UserSession

from . import audit, mfa

_DUMMY_HASH = make_password("not-a-real-password")  # equalise timing for unknown emails


def _register_failure(user: User, reason: str) -> None:
    User.objects.filter(pk=user.pk).update(failed_login_count=F("failed_login_count") + 1)
    user.refresh_from_db(fields=["failed_login_count", "locked_until"])
    audit.record(action="auth.login_failed", actor=user, extra={"reason": reason},
                 object_type="core.user", object_id=str(user.pk))
    if user.failed_login_count >= settings.LOGIN_MAX_FAILURES:
        until = timezone.now() + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
        User.objects.filter(pk=user.pk).update(locked_until=until, failed_login_count=0)
        audit.record(action="auth.locked", actor=user, extra={"until": until.isoformat()},
                     object_type="core.user", object_id=str(user.pk))


def login(request, *, email: str, password: str, otp: str = "", recovery_code: str = "") -> User:
    email = (email or "").strip().lower()
    user = User.objects.filter(email__iexact=email).first()

    # Not wrapped in a transaction on purpose: failure counters and audit rows must persist even when
    # login raises, so each write here commits immediately.
    if user is None:
        check_password(password, _DUMMY_HASH)  # keep timing similar to a real check
        audit.record(action="auth.login_failed", actor_email=email, extra={"reason": "unknown_email"})
        raise AuthFailure("Invalid email or password.")

    if user.locked_until and user.locked_until > timezone.now():
        audit.record(action="auth.login_blocked", actor=user, object_type="core.user", object_id=str(user.pk))
        raise AccountLocked("Account temporarily locked after repeated failures. Try again later.")

    if not user.is_active or not user.check_password(password):
        _register_failure(user, "bad_password" if user.is_active else "inactive")
        raise AuthFailure("Invalid email or password.")

    if user.mfa_enabled:
        if not (otp or recovery_code):
            raise MfaRequired("A verification code is required.")
        if not mfa.verify_login_factor(user=user, otp=otp, recovery_code=recovery_code):
            _register_failure(user, "bad_otp")
            raise AuthFailure("Invalid verification code.", code="invalid_otp")

    User.objects.filter(pk=user.pk).update(failed_login_count=0, locked_until=None)
    django_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    ctx = get_context()
    UserSession.objects.create(
        user=user, session_key=request.session.session_key, ip=ctx.ip, user_agent=ctx.user_agent
    )
    audit.record(action="auth.login", actor=user, object_type="core.user", object_id=str(user.pk))
    return user


def logout(request) -> None:
    user = request.user
    key = request.session.session_key
    if key:
        UserSession.objects.filter(session_key=key).update(revoked_at=timezone.now())
    audit.record(action="auth.logout", actor=user, object_type="core.user", object_id=str(user.pk))
    django_logout(request)


def revoke_session(*, actor: User, session: UserSession) -> None:
    if session.user_id != actor.pk:
        raise ValidationFailure("Not your session.")
    SessionStore(session_key=session.session_key).delete()
    session.revoked_at = timezone.now()
    session.save(update_fields=["revoked_at"])
    audit.record(action="auth.session_revoked", actor=actor, object_type="core.usersession", object_id=str(session.pk))


def revoke_all_sessions(*, user: User, except_key: str | None = None) -> int:
    n = 0
    for s in UserSession.objects.filter(user=user, revoked_at__isnull=True).exclude(session_key=except_key or ""):
        SessionStore(session_key=s.session_key).delete()
        s.revoked_at = timezone.now()
        s.save(update_fields=["revoked_at"])
        n += 1
    return n


@transaction.atomic
def change_password(request, *, user: User, current: str, new: str) -> None:
    if not user.check_password(current):
        raise AuthFailure("Current password is incorrect.")
    try:
        validate_password(new, user=user)
    except DjangoValidationError as exc:
        raise ValidationFailure(" ".join(exc.messages), code="weak_password") from exc
    user.set_password(new)
    user.save()
    update_session_auth_hash(request, user)  # keep the caller's own session alive
    revoked = revoke_all_sessions(user=user, except_key=request.session.session_key)
    audit.record(action="auth.password_changed", actor=user, extra={"other_sessions_revoked": revoked},
                 object_type="core.user", object_id=str(user.pk))
