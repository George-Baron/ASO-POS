"""Device registry: register tills and displays, issue/rotate/revoke their tokens, authenticate a presented token.

A token is 32 random bytes, returned once and stored only as a SHA-256 hash (it has enough entropy that a plain hash is
safe). One active token per device; revoking or rotating takes effect on the next request."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.services import audit, rbac
from apps.sales.models import Device, DeviceToken, Terminal
from apps.sales.models.devices import DISPLAY, KINDS, TERMINAL

MANAGE = "sales.device.manage"
TOKEN_PREFIX = "aso_dev_"
TOUCH_EVERY = timedelta(seconds=60)  # last-seen is written at most once a minute per device


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _issue(actor, device: Device, expires_at: datetime | None) -> str:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    DeviceToken.objects.unscoped().create(device=device, token_hash=_hash(token), prefix=token[:12], expires_at=expires_at,
                                          created_by=actor)
    return token


def register_device(*, actor, terminal: Terminal, kind: str, name: str, serial: str = "",
                    expires_at: datetime | None = None) -> tuple[Device, str]:
    """Returns ``(device, token)``. The token is shown to the caller this once."""
    rbac.require_perm(actor, MANAGE, terminal.company_id, terminal.branch_id)
    if kind not in {k for k, _ in KINDS}:
        raise ValidationFailure("Choose till or display.", code="bad_kind")
    name = (name or "").strip()
    if not name:
        raise ValidationFailure("A device needs a name.", code="name_required")
    if expires_at is not None and expires_at <= timezone.now():
        raise ValidationFailure("The expiry must be in the future.", code="bad_expiry")
    if not terminal.is_active:
        raise Conflict("This terminal is switched off.", code="terminal_inactive")
    try:
        with transaction.atomic():
            if kind == TERMINAL and Device.objects.unscoped().filter(terminal=terminal, kind=TERMINAL,
                                                                     revoked_at__isnull=True).exists():
                raise Conflict("This till already has a registered device. Revoke it first.", code="terminal_already_registered")
            d = Device.objects.unscoped().create(company_id=terminal.company_id, branch_id=terminal.branch_id, terminal=terminal,
                                                 kind=kind, name=name[:100], serial=(serial or "").strip()[:100], registered_by=actor)
            token = _issue(actor, d, expires_at)
            audit.record(action="sales.device.registered", actor=actor, obj=d,
                         after={"kind": kind, "name": d.name, "terminal": terminal.code, "token_prefix": token[:12]})
    except IntegrityError as e:
        if "uniq_active_terminal_device" in str(e):
            raise Conflict("This till already has a registered device. Revoke it first.", code="terminal_already_registered") from e
        raise
    return d, token


def rotate_token(*, actor, device: Device, expires_at: datetime | None = None) -> str:
    rbac.require_perm(actor, MANAGE, device.company_id, device.branch_id)
    with transaction.atomic():
        d = Device.objects.unscoped().select_for_update().get(pk=device.pk)
        if d.revoked_at is not None:
            raise Conflict("This device has been revoked.", code="device_revoked")
        DeviceToken.objects.unscoped().filter(device=d, revoked_at__isnull=True).update(revoked_at=timezone.now())
        token = _issue(actor, d, expires_at)
        audit.record(action="sales.device.token_rotated", actor=actor, obj=d, extra={"token_prefix": token[:12]})
    return token


def revoke_device(*, actor, device: Device, reason: str) -> Device:
    rbac.require_perm(actor, MANAGE, device.company_id, device.branch_id)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("A reason is required to revoke a device.", code="reason_required")
    with transaction.atomic():
        d = Device.objects.unscoped().select_for_update().get(pk=device.pk)
        if d.revoked_at is not None:
            raise Conflict("This device has already been revoked.", code="device_revoked")
        now = timezone.now()
        d.revoked_at, d.revoked_by, d.revoke_reason = now, actor, reason[:255]
        d.save(update_fields=["revoked_at", "revoked_by", "revoke_reason", "updated_at"])
        DeviceToken.objects.unscoped().filter(device=d, revoked_at__isnull=True).update(revoked_at=now)
        audit.record(action="sales.device.revoked", actor=actor, obj=d, extra={"reason": reason[:255]})
    device.revoked_at, device.revoke_reason = d.revoked_at, d.revoke_reason
    return device


@dataclass(frozen=True)
class DeviceCredential:
    device: Device
    token_id: int

    @property
    def is_display(self) -> bool:
        return self.device.kind == DISPLAY


def authenticate_token(raw: str) -> DeviceCredential | None:
    """The credential for a presented token, or None if it is unknown, revoked, expired, or its device or terminal is
    switched off. Touches last-seen (at most once a minute)."""
    if not raw or not raw.startswith(TOKEN_PREFIX) or len(raw) > 200:
        return None
    t = DeviceToken.objects.unscoped().select_related("device", "device__terminal").filter(token_hash=_hash(raw)).first()
    if t is None or t.revoked_at is not None or t.device.revoked_at is not None or not t.device.terminal.is_active:
        return None
    now = timezone.now()
    if t.expires_at is not None and t.expires_at <= now:
        return None
    if t.last_used_at is None or now - t.last_used_at >= TOUCH_EVERY:
        DeviceToken.objects.unscoped().filter(pk=t.pk).update(last_used_at=now)
        Device.objects.unscoped().filter(pk=t.device_id).update(last_seen_at=now)
        t.device.last_seen_at = now
    return DeviceCredential(device=t.device, token_id=t.pk)


def report_app_version(credential: DeviceCredential, app_version: str) -> Device:
    d = credential.device
    Device.objects.unscoped().filter(pk=d.pk).update(app_version=(app_version or "").strip()[:40])
    d.app_version = (app_version or "").strip()[:40]
    return d
