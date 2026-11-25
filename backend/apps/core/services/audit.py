"""Audit writer. Called by services (never by views) so scripts, jobs and sync handlers are audited alike."""

from __future__ import annotations

import json
from typing import Any

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models

from apps.core.context import get_context
from apps.core.models import AuditEvent

SENSITIVE_FIELDS = {
    "password",
    "mfa_secret_encrypted",
    "mfa_pending_secret_encrypted",
    "mfa_recovery_hashes",
    "token_hash",
}


def snapshot(obj: models.Model | None) -> dict[str, Any] | None:
    if obj is None:
        return None
    data: dict[str, Any] = {}
    for field in obj._meta.concrete_fields:
        if field.name in SENSITIVE_FIELDS:
            continue
        data[field.attname] = getattr(obj, field.attname)
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def scope_of(obj: models.Model) -> tuple[int | None, int | None]:
    """Company and branch an object belongs to (for audit and permission checks)."""
    from apps.core.models import Company

    if isinstance(obj, Company):
        return obj.pk, None
    company_id = getattr(obj, "company_id", None)
    branch_id = getattr(obj, "branch_id", None)
    if obj._meta.model_name == "branch":
        branch_id = obj.pk
    return company_id, branch_id


def record(
    *,
    action: str,
    actor=None,
    obj: models.Model | None = None,
    company_id: int | None = None,
    branch_id: int | None = None,
    before: dict | None = None,
    after: dict | None = None,
    extra: dict | None = None,
    object_type: str = "",
    object_id: str = "",
    actor_email: str = "",
) -> AuditEvent:
    if obj is not None:
        object_type = object_type or obj._meta.label_lower
        object_id = object_id or str(obj.pk)
        obj_company, obj_branch = scope_of(obj)
        company_id = company_id if company_id is not None else obj_company
        branch_id = branch_id if branch_id is not None else obj_branch
    ctx = get_context()
    if actor is not None and getattr(actor, "is_authenticated", False):
        actor_id, actor_email = actor.pk, actor.email
    else:
        actor_id = None
    return AuditEvent.objects.create(
        actor_id=actor_id,
        actor_email=actor_email,
        company_id=company_id,
        branch_id=branch_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        before=before,
        after=after,
        extra=extra,
        request_id=ctx.request_id,
        ip=ctx.ip,
        terminal_id=ctx.terminal_id,
    )
