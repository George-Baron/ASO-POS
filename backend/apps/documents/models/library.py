"""Document library: versioned files with access by role and branch, and retention set by the company."""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models.scoping import ScopedModel, TimeStamped

U = settings.AUTH_USER_MODEL


class Document(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"  # the service decides who may see a document: role and branch rules need more than the scope filter gives
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=200)
    category = models.CharField(max_length=60)
    linked_type = models.CharField(max_length=40, blank=True)  # e.g. expense, supplier, employee
    linked_id = models.CharField(max_length=40, blank=True)
    allowed_role_ids = models.JSONField(default=list)  # empty = anyone who may view the library at that branch
    current_version = models.PositiveIntegerField(default=1)
    retention_until = models.DateField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")


class DocumentVersion(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "document__company_id"
    SCOPE_VISIBILITY = "any"
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="versions")
    version_no = models.PositiveIntegerField()
    filename = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    content = models.BinaryField()
    note = models.CharField(max_length=300, blank=True)
    uploaded_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["document", "version_no"], name="uniq_document_version")]


class RetentionRule(ScopedModel, TimeStamped):
    """How long documents of a category must be kept. The company types the number of days; none is built in."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    category = models.CharField(max_length=60)
    retain_days = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(Lower("category"), "company", name="uniq_retention_category")]
