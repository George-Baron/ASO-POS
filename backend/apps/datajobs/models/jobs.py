"""CSV import jobs. Row problems are stored, never hidden; a rerun of the same file creates nothing twice."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class ImportJob(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20)
    filename = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64)
    total = models.PositiveIntegerField(default=0)
    created_rows = models.PositiveIntegerField(default=0)
    skipped_rows = models.PositiveIntegerField(default=0)  # already there (natural key matched): nothing changed
    error_rows = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")


class ImportRowError(ScopedModel):
    SCOPE_COMPANY = "job__company_id"
    SCOPE_VISIBILITY = "any"
    job = models.ForeignKey(ImportJob, on_delete=models.PROTECT, related_name="errors")
    row_no = models.PositiveIntegerField()
    code = models.CharField(max_length=60)
    message = models.CharField(max_length=300)
    raw = models.JSONField(default=dict)
