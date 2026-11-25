"""Permission checks, scoped role assignment and separation-of-duties validation."""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Q

from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.core.models import (
    Branch,
    Company,
    IncompatibleRolePair,
    Role,
    RoleAssignment,
    User,
)
from apps.core.permissions_catalogue import grants, is_valid_permission

from . import audit


@dataclass(frozen=True)
class Grant:
    permissions: frozenset[str]
    company_id: int
    branch_id: int | None
    requires_mfa: bool


def user_grants(user) -> list[Grant]:
    cached = getattr(user, "_grants_cache", None)
    if cached is not None:
        return cached
    rows = (
        RoleAssignment.objects.unscoped()
        .filter(user_id=user.pk)
        .select_related("role")
        .values_list("role__permissions", "company_id", "branch_id", "role__requires_mfa")
    )
    result = [Grant(frozenset(p), c, b, m) for p, c, b, m in rows]
    user._grants_cache = result
    return result


def invalidate(user) -> None:
    for attr in ("_grants_cache", "_scope_cache"):
        if hasattr(user, attr):
            delattr(user, attr)


def has_perm(user, perm: str, company_id: int | None = None, branch_id: int | None = None) -> bool:
    """Scoped check. ``company_id=None`` asks "does the user hold this permission anywhere?"."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_superuser:
        return True
    for g in user_grants(user):
        if not any(grants(p, perm) for p in g.permissions):
            continue
        if company_id is None:
            return True
        if g.company_id != company_id:
            continue
        if g.branch_id is None or branch_id is None or g.branch_id == branch_id:
            # branch_id None on the object = company-level record: only company-wide grants cover it.
            if g.branch_id is None or branch_id is not None:
                return True
    return False


def has_company_perm(user, perm: str, company_id: int) -> bool:
    """For company-level records that every branch may see (customers): a grant at any branch of the company counts."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return any(g.company_id == company_id and any(grants(p, perm) for p in g.permissions) for g in user_grants(user))


def require_company_perm(user, perm: str, company_id: int) -> None:
    if not has_company_perm(user, perm, company_id):
        raise PermissionFailure(f"Missing permission {perm}")


def require_perm(user, perm: str, company_id: int | None = None, branch_id: int | None = None) -> None:
    if not has_perm(user, perm, company_id, branch_id):
        raise PermissionFailure(f"Missing permission {perm}")


def permission_summary(user) -> list[dict]:
    if user.is_superuser:
        return [{"permission": "*", "company_id": None, "branch_id": None}]
    out = set()
    for g in user_grants(user):
        for p in g.permissions:
            out.add((p, g.company_id, g.branch_id))
    return [
        {"permission": p, "company_id": c, "branch_id": b}
        for p, c, b in sorted(out, key=lambda t: (t[0], t[1], t[2] or 0))
    ]


def user_requires_mfa(user) -> bool:
    return any(g.requires_mfa for g in user_grants(user))


def validate_permission_codes(codes: list[str]) -> None:
    bad = [c for c in codes if not is_valid_permission(c)]
    if bad:
        raise ValidationFailure(f"Unknown permission codes: {', '.join(bad)}")


def check_separation_of_duties(user: User, role: Role, company: Company) -> None:
    held = set(
        RoleAssignment.objects.unscoped()
        .filter(user=user, company=company)
        .values_list("role_id", flat=True)
    )
    if not held:
        return
    pairs = IncompatibleRolePair.objects.filter(
        Q(role_a=role, role_b__in=held) | Q(role_b=role, role_a__in=held)
    )
    if pairs.exists():
        names = ", ".join(
            sorted({p.role_a.name for p in pairs.select_related("role_a")} | {p.role_b.name for p in pairs.select_related("role_b")})
        )
        raise ValidationFailure(
            f"Separation of duties: {role.name} is incompatible with a role this user already holds ({names}).",
            code="separation_of_duties",
        )


@transaction.atomic
def assign_role(
    *, actor, user: User, role: Role, company: Company, branch: Branch | None = None
) -> RoleAssignment:
    if branch is not None and branch.company_id != company.pk:
        raise ValidationFailure("Branch does not belong to the company.")
    require_perm(actor, "core.assignment.manage", company.pk, branch.pk if branch else None)
    check_separation_of_duties(user, role, company)
    existing = RoleAssignment.objects.unscoped().filter(user=user, role=role, company=company, branch=branch)
    if existing.exists():
        raise ValidationFailure("This user already holds that role in that scope.", code="duplicate")
    obj = RoleAssignment.objects.unscoped().create(
        user=user, role=role, company=company, branch=branch, created_by=actor
    )
    invalidate(user)
    audit.record(action="roleassignment.create", actor=actor, obj=obj, after=audit.snapshot(obj))
    return obj


@transaction.atomic
def revoke_assignment(*, actor, assignment: RoleAssignment) -> None:
    require_perm(actor, "core.assignment.manage", assignment.company_id, assignment.branch_id)
    before = audit.snapshot(assignment)
    user = assignment.user
    company_id, branch_id = assignment.company_id, assignment.branch_id
    assignment.delete()
    invalidate(user)
    audit.record(
        action="roleassignment.delete",
        actor=actor,
        object_type="core.roleassignment",
        object_id=str(before["id"] if before else ""),
        company_id=company_id,
        branch_id=branch_id,
        before=before,
    )


@transaction.atomic
def save_role(*, actor, role: Role | None, data: dict) -> Role:
    if not getattr(actor, "is_superuser", False):
        raise PermissionFailure("Only platform administrators may define roles.")
    validate_permission_codes(list(data.get("permissions", [])))
    before = audit.snapshot(role) if role else None
    role = role or Role()
    for k, v in data.items():
        setattr(role, k, v)
    role.save()
    audit.record(
        action="role.update" if before else "role.create",
        actor=actor,
        obj=role,
        before=before,
        after=audit.snapshot(role),
    )
    # Role changes alter effective permissions: drop cached grants on assigned users' next request (per-request cache).
    return role


@transaction.atomic
def add_incompatible_pair(*, actor, role_a: Role, role_b: Role, reason: str = "") -> IncompatibleRolePair:
    if not getattr(actor, "is_superuser", False):
        raise PermissionFailure("Only platform administrators may define incompatible roles.")
    if role_a.pk == role_b.pk:
        raise ValidationFailure("A role cannot be incompatible with itself.")
    a, b = sorted([role_a, role_b], key=lambda r: r.pk)
    pair, _ = IncompatibleRolePair.objects.get_or_create(role_a=a, role_b=b, defaults={"reason": reason})
    audit.record(action="incompatiblerolepair.create", actor=actor, obj=pair, after=audit.snapshot(pair))
    return pair
