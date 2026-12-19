"""HR. The staff directory is payroll's Employee (one list of people); HR adds attendance, leave, recruitment, training and appraisals. Pay and bank fields are never shown here."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped

U = settings.AUTH_USER_MODEL


class AttendanceRecord(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey("payroll.Employee", on_delete=models.PROTECT, related_name="+")
    work_date = models.DateField()
    clock_in = models.DateTimeField()
    clock_out = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=10, default="manual")  # manual | device
    note = models.CharField(max_length=300, blank=True)
    recorded_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["employee", "work_date"], name="uniq_attendance_day"),
                       models.CheckConstraint(condition=models.Q(clock_out__isnull=True) | models.Q(clock_out__gte=models.F("clock_in")), name="attendance_out_after_in")]


class LeaveType(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=80)
    days_per_year = models.DecimalField(max_digits=6, decimal_places=2)  # typed by the company
    is_paid = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="uniq_leave_type_name"),
                       models.CheckConstraint(condition=models.Q(days_per_year__gte=0), name="leave_days_not_negative")]


class LeaveRequest(ScopedModel, TimeStamped):
    """pending (waiting in the approval engine) -> approved | rejected | cancelled."""
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey("payroll.Employee", on_delete=models.PROTECT, related_name="+")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="+")
    start_date = models.DateField()
    end_date = models.DateField()
    days = models.DecimalField(max_digits=6, decimal_places=2)
    reason = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, default="pending")
    requested_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(end_date__gte=models.F("start_date"), days__gt=0), name="leave_dates_sane"),
                       models.CheckConstraint(condition=models.Q(status__in=["pending", "approved", "rejected", "cancelled"]), name="leave_status_known")]


class Vacancy(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    title = models.CharField(max_length=150)
    description = models.CharField(max_length=2000, blank=True)
    openings = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=10, default="open")  # open | closed
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")


class Candidate(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "vacancy__company_id"
    SCOPE_VISIBILITY = "any"
    vacancy = models.ForeignKey(Vacancy, on_delete=models.PROTECT, related_name="candidates")
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=40, blank=True)
    email = models.CharField(max_length=254, blank=True)
    stage = models.CharField(max_length=12, default="applied")  # applied | screening | interview | offer | hired | rejected
    notes = models.CharField(max_length=1000, blank=True)


class TrainingCourse(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=150)
    provider = models.CharField(max_length=150, blank=True)
    valid_months = models.PositiveSmallIntegerField(null=True, blank=True)  # how long a certificate lasts, if it expires
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="uniq_training_course_name")]


class TrainingRecord(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey("payroll.Employee", on_delete=models.PROTECT, related_name="+")
    course = models.ForeignKey(TrainingCourse, on_delete=models.PROTECT, related_name="+")
    completed_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True)
    certificate_ref = models.CharField(max_length=100, blank=True)
    recorded_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")


class Appraisal(ScopedModel, TimeStamped):
    """draft -> submitted -> closed. Visible only to people holding hr.appraisal.manage."""
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey("payroll.Employee", on_delete=models.PROTECT, related_name="+")
    period_label = models.CharField(max_length=40)
    reviewer = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    rating = models.PositiveSmallIntegerField(null=True, blank=True)  # 1 to 5
    strengths = models.CharField(max_length=2000, blank=True)
    improvements = models.CharField(max_length=2000, blank=True)
    status = models.CharField(max_length=10, default="draft")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["employee", "period_label"], name="uniq_appraisal_period"),
                       models.CheckConstraint(condition=models.Q(rating__isnull=True) | models.Q(rating__gte=1, rating__lte=5), name="appraisal_rating_range"),
                       models.CheckConstraint(condition=models.Q(status__in=["draft", "submitted", "closed"]), name="appraisal_status_known")]
