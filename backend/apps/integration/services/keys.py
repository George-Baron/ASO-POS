"""API keys: created with scopes the creator holds, stored hashed, checked against the database on every request."""
from __future__ import annotations

import hashlib
import hmac
import secrets

from django.core.cache import cache
from django.utils import timezone

from apps.core.context import get_context
from apps.core.exceptions import Conflict, NotFound, PermissionFailure, ValidationFailure
from apps.core.permissions_catalogue import PERMISSIONS
from apps.core.services import audit, rbac
from apps.integration.models import ApiKey, IntegrationLog


class RateLimited(Exception):
    pass


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def create_key(*, actor, company, name: str, scopes: list[str], rate_per_minute: int = 60) -> tuple[ApiKey, str]:
    rbac.require_company_perm(actor, "integration.apikey.manage", company.pk)
    if not name.strip():
        raise ValidationFailure("Give the key a name.", code="name_required")
    if not scopes:
        raise ValidationFailure("Choose at least one scope.", code="scope_required")
    for s in scopes:
        if s not in PERMISSIONS:
            raise ValidationFailure(f"Unknown scope {s}.", code="unknown_scope")
        if not rbac.has_company_perm(actor, s, company.pk):
            raise PermissionFailure(f"You cannot give a key a permission you do not hold ({s}).", code="scope_exceeds_creator")
    if not 1 <= rate_per_minute <= 6000:
        raise ValidationFailure("Rate must be between 1 and 6000 per minute.", code="bad_rate")
    prefix, secret = "ak_" + secrets.token_hex(4), secrets.token_urlsafe(32)
    key = ApiKey.objects.unscoped().create(company=company, name=name.strip(), prefix=prefix, secret_hash=_hash(secret), scopes=sorted(set(scopes)),
                                           rate_per_minute=rate_per_minute, created_by=actor)
    audit.record(action="integration.apikey.create", actor=actor, obj=key, extra={"scopes": key.scopes})
    return key, f"{prefix}.{secret}"


def revoke_key(*, actor, key_id: int) -> ApiKey:
    key = ApiKey.objects.unscoped().filter(pk=key_id).first()
    if key is None:
        raise NotFound("Unknown key.")
    rbac.require_company_perm(actor, "integration.apikey.manage", key.company_id)
    if key.revoked_at:
        raise Conflict("Already revoked.", code="already_revoked")
    key.revoked_at, key.revoked_by = timezone.now(), actor
    key.save(update_fields=["revoked_at", "revoked_by", "updated_at"])
    audit.record(action="integration.apikey.revoke", actor=actor, obj=key)
    return key


def authenticate(raw: str) -> ApiKey | None:
    """Looks the key up in the database every time, so revoking takes effect on the next request."""
    prefix, _, secret = (raw or "").partition(".")
    key = ApiKey.objects.unscoped().select_related("created_by").filter(prefix=prefix).first() if prefix and secret else None
    if key is None or not hmac.compare_digest(key.secret_hash, _hash(secret)):
        return None
    if key.revoked_at or not key.created_by.is_active:
        return None
    return key


def enforce_rate(key: ApiKey) -> None:
    bucket = f"apikey:{key.pk}:{int(timezone.now().timestamp() // 60)}"
    cache.add(bucket, 0, 120)
    if cache.incr(bucket) > key.rate_per_minute:
        raise RateLimited()


def key_allows(key: ApiKey, perm: str) -> bool:
    """Both must agree: the key's scope and what the creator may still do today."""
    return perm in key.scopes and rbac.has_company_perm(key.created_by, perm, key.company_id)


def log(*, company_id: int, direction: str, subject: str, action: str, status_code: int, detail: str = "") -> None:
    IntegrationLog.objects.unscoped().create(company_id=company_id, direction=direction, request_id=get_context().request_id or "", subject=subject,
                                             action=action[:200], status_code=status_code, detail=detail[:300])
