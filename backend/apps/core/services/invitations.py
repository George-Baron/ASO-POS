"""Invitation-only sign-up. Raw tokens exist only in the email; the database stores a SHA-256 hash."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company, Invitation, Role, User

from . import audit, rbac


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@transaction.atomic
def invite(*, actor: User, email: str, assignments: list[dict]) -> tuple[Invitation, str]:
    """``assignments``: [{"role": Role, "company": Company, "branch": Branch|None}, ...]."""
    email = email.strip().lower()
    if not assignments:
        raise ValidationFailure("At least one role assignment is required.")
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationFailure("A user with this email already exists.", code="duplicate")
    for a in assignments:
        branch = a.get("branch")
        if branch is not None and branch.company_id != a["company"].pk:
            raise ValidationFailure("Branch does not belong to the company.")
        rbac.require_perm(actor, "core.user.invite", a["company"].pk, branch.pk if branch else None)
        rbac.require_perm(actor, "core.assignment.manage", a["company"].pk, branch.pk if branch else None)
    token = secrets.token_urlsafe(32)
    inv = Invitation.objects.create(
        email=email,
        token_hash=_hash(token),
        invited_by=actor,
        assignments=[
            {"role": a["role"].pk, "company": a["company"].pk, "branch": a["branch"].pk if a.get("branch") else None}
            for a in assignments
        ],
        expires_at=timezone.now() + timedelta(hours=settings.INVITATION_TTL_HOURS),
    )
    audit.record(action="invitation.create", actor=actor, obj=inv,
                 company_id=assignments[0]["company"].pk, after=audit.snapshot(inv))
    link = f"{settings.FRONTEND_URL}/accept-invite?token={token}"
    send_mail(
        subject="You have been invited to Aso ERP",
        message=f"You were invited by {actor.full_name or actor.email}.\n\nAccept: {link}\n\nThis link expires in "
        f"{settings.INVITATION_TTL_HOURS} hours.",
        from_email=None,
        recipient_list=[email],
    )
    return inv, token


@transaction.atomic
def revoke(*, actor: User, invitation: Invitation) -> None:
    if invitation.accepted_at or invitation.revoked_at:
        raise ValidationFailure("Invitation is no longer pending.")
    first = invitation.assignments[0]
    rbac.require_perm(actor, "core.user.invite", first["company"], first["branch"])
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["revoked_at", "updated_at"])
    audit.record(action="invitation.revoke", actor=actor, obj=invitation, company_id=first["company"])


@transaction.atomic
def accept(*, token: str, password: str, full_name: str) -> User:
    inv = Invitation.objects.select_for_update().filter(token_hash=_hash(token)).first()
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at < timezone.now():
        raise ValidationFailure("This invitation is invalid or has expired.", code="invalid_invitation")
    if User.objects.filter(email__iexact=inv.email).exists():
        raise ValidationFailure("A user with this email already exists.", code="duplicate")
    candidate = User(email=inv.email, full_name=full_name)
    try:
        validate_password(password, user=candidate)
    except DjangoValidationError as exc:
        raise ValidationFailure(" ".join(exc.messages), code="weak_password") from exc
    user = User.objects.create_user(inv.email, password, full_name=full_name)
    for a in inv.assignments:
        role = Role.objects.get(pk=a["role"])
        company = Company.objects.unscoped().get(pk=a["company"])
        branch = Branch.objects.unscoped().get(pk=a["branch"]) if a["branch"] else None
        # SoD is re-checked at acceptance; the inviter's authority was verified at invite time.
        rbac.check_separation_of_duties(user, role, company)
        obj = _create_assignment(user, role, company, branch, inv.invited_by)
        audit.record(action="roleassignment.create", actor=user, obj=obj, after=audit.snapshot(obj))
    inv.accepted_at = timezone.now()
    inv.save(update_fields=["accepted_at", "updated_at"])
    audit.record(action="invitation.accept", actor=user, obj=inv, company_id=inv.assignments[0]["company"])
    audit.record(action="user.create", actor=user, obj=user, after=audit.snapshot(user))
    return user


def _create_assignment(user, role, company, branch, created_by):
    from apps.core.models import RoleAssignment

    return RoleAssignment.objects.unscoped().create(
        user=user, role=role, company=company, branch=branch, created_by=created_by
    )
