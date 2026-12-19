from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F, Q

from .identity import User
from .scoping import ScopedModel, TimeStamped
from .tenancy import Branch, Company


class Role(TimeStamped):
    """A named bundle of permission codes. Role *definitions* are global; *assignments* are scoped."""

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=300, blank=True)
    permissions = ArrayField(models.CharField(max_length=100), default=list, blank=True)
    requires_mfa = models.BooleanField(default=False)
    is_system = models.BooleanField(default=False)

    def __str__(self) -> str:
        return self.name


class RoleAssignment(ScopedModel, TimeStamped):
    """User holds Role within a company (branch null = every branch) or a single branch."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="assignments")
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="assignments")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="role_assignments")
    branch = models.ForeignKey(
        Branch, null=True, blank=True, on_delete=models.PROTECT, related_name="role_assignments"
    )
    created_by = models.ForeignKey(
        User, null=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    # Temporary / delegated access: past ``expires_at`` the assignment grants nothing (it stays as history).
    expires_at = models.DateTimeField(null=True, blank=True)
    delegated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    reason = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "role", "company"],
                condition=Q(branch__isnull=True),
                name="uniq_assignment_company_scope",
            ),
            models.UniqueConstraint(
                fields=["user", "role", "company", "branch"],
                condition=Q(branch__isnull=False),
                name="uniq_assignment_branch_scope",
            ),
        ]


class IncompatibleRolePair(TimeStamped):
    """Separation of duties: a user may not hold both roles within one company."""

    role_a = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="+")
    role_b = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="+")
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(role_a__lt=F("role_b")), name="incompatible_pair_ordered"),
            models.UniqueConstraint(fields=["role_a", "role_b"], name="uniq_incompatible_pair"),
        ]
