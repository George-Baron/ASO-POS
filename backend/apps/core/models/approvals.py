from decimal import Decimal

from django.db import models
from django.db.models import Q

from .identity import User
from .rbac import Role
from .scoping import ScopedModel, TimeStamped
from .tenancy import Branch, Company


class ApprovalPolicy(ScopedModel, TimeStamped):
    """Applies to ``doc_type`` documents of a company whose amount is within [min_amount, max_amount)."""

    SCOPE_COMPANY = "company_id"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="approval_policies")
    doc_type = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    min_amount = models.DecimalField(max_digits=20, decimal_places=4, default=Decimal("0"))
    max_amount = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    creator_cannot_approve = models.BooleanField(default=True)
    poster_cannot_approve = models.BooleanField(default=True)
    distinct_approvers = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(max_amount__isnull=True) | Q(max_amount__gt=models.F("min_amount")),
                name="approval_policy_amount_range",
            )
        ]
        indexes = [models.Index(fields=["company", "doc_type", "is_active"])]


class ApprovalPolicyStep(models.Model):
    policy = models.ForeignKey(ApprovalPolicy, on_delete=models.CASCADE, related_name="steps")
    order = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=120, blank=True)
    approver_role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["order"]
        constraints = [models.UniqueConstraint(fields=["policy", "order"], name="uniq_policy_step_order")]


class ApprovalRequest(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    PENDING, APPROVED, REJECTED, CANCELLED = "pending", "approved", "rejected", "cancelled"
    STATUS_CHOICES = [(s, s.title()) for s in (PENDING, APPROVED, REJECTED, CANCELLED)]

    reference = models.CharField(max_length=40)
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="approval_requests")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    policy = models.ForeignKey(ApprovalPolicy, null=True, on_delete=models.PROTECT, related_name="requests")
    doc_type = models.CharField(max_length=40)
    doc_id = models.CharField(max_length=64)
    summary = models.CharField(max_length=300, blank=True)
    amount = models.DecimalField(max_digits=20, decimal_places=4, default=Decimal("0"))
    currency = models.CharField(max_length=3, default="NGN")
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    poster = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    current_step = models.PositiveSmallIntegerField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    step_started_at = models.DateTimeField(null=True, blank=True)  # when the current step began waiting
    escalated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            # numbers run per branch (numbering.allocate), so uniqueness is per (company, branch); head office has no branch
            models.UniqueConstraint(fields=["company", "branch", "reference"], nulls_distinct=False,
                                    name="uniq_approval_reference"),
            models.UniqueConstraint(
                fields=["company", "doc_type", "doc_id"],
                condition=Q(status="pending"),
                name="one_pending_approval_per_document",
            ),
        ]


class ApprovalDecision(models.Model):
    request = models.ForeignKey(ApprovalRequest, on_delete=models.CASCADE, related_name="decisions")
    step_order = models.PositiveSmallIntegerField()
    decided_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decision = models.CharField(max_length=10)  # approve | reject
    comment = models.CharField(max_length=500, blank=True)
    on_behalf_of = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class ApprovalDelegation(ScopedModel, TimeStamped):
    """The delegator lends their approving authority to the delegate until ``ends_at``. After that it grants nothing."""

    SCOPE_COMPANY = "company_id"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")
    delegator = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    delegate = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    reason = models.CharField(max_length=300)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(condition=Q(ends_at__gt=models.F("starts_at")), name="delegation_dates_ordered"),
            models.CheckConstraint(condition=~Q(delegator=models.F("delegate")), name="delegation_not_to_self"),
        ]
