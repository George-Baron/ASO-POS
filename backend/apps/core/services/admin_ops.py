"""Administration actions that are more than a field edit: closing a branch, unlocking a user, access review."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, RoleAssignment, User, UserSession
from apps.core.services import audit, rbac
from apps.core.services import auth as auth_service


@transaction.atomic
def close_branch(*, actor, branch: Branch, reason: str) -> Branch:
    rbac.require_perm(actor, "core.branch.manage", branch.company_id, branch.pk)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to close a branch.", code="reason_required")
    if not branch.is_active:
        raise Conflict("This branch is already closed.", code="already_closed")
    before = audit.snapshot(branch)
    branch.is_active, branch.closed_at, branch.closed_reason = False, timezone.now(), reason.strip()[:300]
    branch.save(update_fields=["is_active", "closed_at", "closed_reason", "updated_at"])
    audit.record(action="branch.close", actor=actor, obj=branch, before=before, after=audit.snapshot(branch))
    return branch


@transaction.atomic
def reopen_branch(*, actor, branch: Branch, reason: str) -> Branch:
    rbac.require_perm(actor, "core.branch.manage", branch.company_id, branch.pk)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reopen a branch.", code="reason_required")
    if branch.is_active:
        raise Conflict("This branch is already open.", code="already_open")
    before = audit.snapshot(branch)
    branch.is_active, branch.closed_at, branch.closed_reason = True, None, ""
    branch.save(update_fields=["is_active", "closed_at", "closed_reason", "updated_at"])
    audit.record(action="branch.reopen", actor=actor, obj=branch, before=before, after=audit.snapshot(branch), extra={"reason": reason.strip()[:300]})
    return branch


def _shares_scope(actor, target: User) -> bool:
    if actor.is_superuser:
        return True
    scopes = RoleAssignment.objects.unscoped().filter(user=target).values_list("company_id", "branch_id")
    return any(rbac.has_perm(actor, "core.session.manage", c, b) for c, b in scopes)


@transaction.atomic
def unlock_user(*, actor, target: User) -> User:
    if not _shares_scope(actor, target):
        rbac.require_perm(actor, "core.session.manage", -1)  # raises PermissionFailure
    User.objects.filter(pk=target.pk).update(failed_login_count=0, locked_until=None)
    audit.record(action="user.unlock", actor=actor, object_type="core.user", object_id=str(target.pk))
    target.refresh_from_db()
    return target


@transaction.atomic
def sign_out_everywhere(*, actor, target: User) -> int:
    if not _shares_scope(actor, target):
        rbac.require_perm(actor, "core.session.manage", -1)
    n = UserSession.objects.filter(user=target, revoked_at__isnull=True).count()
    auth_service.revoke_all_sessions(user=target)
    audit.record(action="user.sign_out_everywhere", actor=actor, object_type="core.user", object_id=str(target.pk), extra={"sessions": n})
    return n


def access_review(*, actor, company_id: int) -> list[dict]:
    """Every person with access in the company: roles, where, when it ends, last seen, two-step sign-in."""
    rbac.require_perm(actor, "core.accessreview.view", company_id)
    rows = (RoleAssignment.objects.unscoped().filter(company_id=company_id).select_related("user", "role", "branch", "delegated_by").order_by("user__email", "role__name"))
    now = timezone.now()
    by_user: dict[int, dict] = {}
    for a in rows:
        u = by_user.setdefault(a.user_id, {"user": a.user_id, "email": a.user.email, "full_name": a.user.full_name, "is_active": a.user.is_active,
                                           "mfa_enabled": a.user.mfa_enabled, "locked": bool(a.user.locked_until and a.user.locked_until > now), "roles": []})
        u["roles"].append({"assignment": a.pk, "role": a.role.name, "branch": a.branch.name if a.branch else None, "temporary": a.expires_at is not None,
                           "expires_at": a.expires_at.isoformat() if a.expires_at else None, "expired": bool(a.expires_at and a.expires_at <= now),
                           "delegated_by": a.delegated_by.email if a.delegated_by else None, "reason": a.reason})
    seen = dict(UserSession.objects.filter(user_id__in=by_user.keys()).order_by("user_id", "last_seen_at").values_list("user_id", "last_seen_at"))
    for uid, u in by_user.items():
        u["last_seen_at"] = seen[uid].isoformat() if uid in seen else None
    return list(by_user.values())


def role_history(*, actor, role_id: int) -> list[dict]:
    from apps.core.models import AuditEvent
    if not (actor.is_superuser or rbac.has_perm(actor, "core.role.view")):
        rbac.require_perm(actor, "core.role.view")
    out = []
    for e in AuditEvent.objects.unscoped().filter(object_type="core.role", object_id=str(role_id)).order_by("-id"):
        b = set((e.before or {}).get("permissions") or [])
        a = set((e.after or {}).get("permissions") or [])
        out.append({"at": e.occurred_at.isoformat(), "by": e.actor_email, "action": e.action, "added": sorted(a - b), "removed": sorted(b - a)})
    return out
