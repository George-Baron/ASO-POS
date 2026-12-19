"""Maintenance of the shared asset register (accounting.FixedAsset): work orders and preventive schedules."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped

U = settings.AUTH_USER_MODEL


class PreventiveSchedule(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    asset = models.ForeignKey("accounting.FixedAsset", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=200)
    interval_days = models.PositiveIntegerField()
    next_due = models.DateField()
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(interval_days__gt=0), name="schedule_interval_positive")]


class WorkOrder(ScopedModel, TimeStamped):
    """open -> in_progress -> done, or cancelled. A preventive order comes from a schedule; one open order per schedule at a time."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    asset = models.ForeignKey("accounting.FixedAsset", on_delete=models.PROTECT, related_name="+")
    schedule = models.ForeignKey(PreventiveSchedule, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    kind = models.CharField(max_length=12, default="corrective")  # corrective | preventive
    description = models.CharField(max_length=1000)
    status = models.CharField(max_length=12, default="open")
    due_date = models.DateField(null=True, blank=True)
    assigned_to = models.CharField(max_length=120, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_on = models.DateField(null=True, blank=True)
    labour_cost = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    parts_cost = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    downtime_hours = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    outcome = models.CharField(max_length=1000, blank=True)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="uniq_workorder_reference"),
                       models.UniqueConstraint(fields=["schedule"], condition=models.Q(status__in=["open", "in_progress"], schedule__isnull=False), name="one_open_order_per_schedule"),
                       models.CheckConstraint(condition=models.Q(status__in=["open", "in_progress", "done", "cancelled"]), name="workorder_status_known"),
                       models.CheckConstraint(condition=models.Q(labour_cost__gte=0, parts_cost__gte=0, downtime_hours__gte=0), name="workorder_costs_not_negative")]
