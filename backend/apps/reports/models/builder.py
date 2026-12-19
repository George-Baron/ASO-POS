"""Saved report definitions and schedules. A definition stores only choices (metric, grouping, period); every figure is read from posted records when it runs."""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models.scoping import ScopedModel, TimeStamped

U = settings.AUTH_USER_MODEL


class ReportDefinition(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    metric = models.CharField(max_length=40)
    group_by = models.CharField(max_length=20)
    period_kind = models.CharField(max_length=20, default="this_month")  # this_month | last_month | last_30_days | custom
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(Lower("name"), "company", name="uniq_report_definition_name")]


class ReportSchedule(ScopedModel, TimeStamped):
    """Runs as the person who created it, so it can never show more than they may see. Results are saved to the document library until a mail provider is connected."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    definition = models.ForeignKey(ReportDefinition, on_delete=models.PROTECT, related_name="+")
    frequency = models.CharField(max_length=10)  # daily | weekly | monthly
    file_format = models.CharField(max_length=5, default="xlsx")  # xlsx | pdf | csv
    next_run = models.DateField()
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_document_id = models.BigIntegerField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
