from django.db import models
from django.db.models import Q

from .scoping import ScopedModel, TimeStamped
from .tenancy import Branch, Company


class NumberSequence(ScopedModel, TimeStamped):
    """One counter per (company, branch?, doc_type, period). Allocated with ``SELECT ... FOR UPDATE``
    inside the caller's transaction, so a rolled-back document leaves no gap."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    RESET_NEVER, RESET_YEARLY, RESET_MONTHLY = "never", "yearly", "monthly"
    RESET_CHOICES = [(RESET_NEVER, "Never"), (RESET_YEARLY, "Yearly"), (RESET_MONTHLY, "Monthly")]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="number_sequences")
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    doc_type = models.CharField(max_length=40)
    period = models.CharField(max_length=7, blank=True, default="")  # "", "2026", "2026-11"
    prefix = models.CharField(max_length=20)
    padding = models.PositiveSmallIntegerField(default=5)
    reset = models.CharField(max_length=10, choices=RESET_CHOICES, default=RESET_YEARLY)
    next_value = models.BigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "doc_type", "period"],
                condition=Q(branch__isnull=True),
                name="uniq_numseq_company_level",
            ),
            models.UniqueConstraint(
                fields=["company", "branch", "doc_type", "period"],
                condition=Q(branch__isnull=False),
                name="uniq_numseq_branch_level",
            ),
        ]
