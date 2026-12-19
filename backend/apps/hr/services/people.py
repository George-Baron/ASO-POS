"""Directory (no pay fields), attendance, recruitment, training and appraisals."""
from __future__ import annotations

from datetime import date, datetime

from django.db import IntegrityError, transaction

from apps.core.exceptions import Conflict, NotFound, PermissionFailure, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.hr.models import Appraisal, AttendanceRecord, Candidate, TrainingCourse, TrainingRecord, Vacancy
from apps.payroll.models import Employee


def add_months(d: date, n: int) -> date:
    import calendar
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


DIRECTORY, ATTENDANCE, RECRUIT, TRAINING, APPRAISAL = "hr.directory.view", "hr.attendance.manage", "hr.recruitment.manage", "hr.training.manage", "hr.appraisal.manage"
STAGES = ["applied", "screening", "interview", "offer", "hired", "rejected"]
DIRECTORY_FIELDS = ("id", "code", "full_name", "department", "job_title", "phone", "start_date", "branch_id", "is_active")  # never pay, never bank


def directory(user, company_id: int) -> list[dict]:
    rbac.require_perm(user, DIRECTORY, company_id)
    return list(Employee.objects.for_user(user).filter(company_id=company_id).order_by("full_name").values(*DIRECTORY_FIELDS))


def employee_for(user, perm: str, employee_id: int) -> Employee:
    e = Employee.objects.for_user(user).filter(pk=employee_id).first()
    if e is None:
        raise NotFound("Unknown employee.")
    rbac.require_perm(user, perm, e.company_id, e.branch_id)
    return e


def clock(*, actor, employee: Employee, work_date: date, clock_in: datetime, clock_out: datetime | None = None, source="manual", note="") -> AttendanceRecord:
    """One record per person per day. Calling again for the same day sets the clock-out (or corrects the times)."""
    rbac.require_perm(actor, ATTENDANCE, employee.company_id, employee.branch_id)
    if clock_out and clock_out < clock_in:
        raise ValidationFailure("Clock-out is before clock-in.", code="bad_times")
    with transaction.atomic():
        r = AttendanceRecord.objects.unscoped().select_for_update().filter(employee=employee, work_date=work_date).first()
        if r is None:
            r = AttendanceRecord.objects.unscoped().create(company_id=employee.company_id, branch_id=employee.branch_id, employee=employee, work_date=work_date, clock_in=clock_in,
                                                            clock_out=clock_out, source=source, note=note[:300], recorded_by=actor)
            audit.record(action="hr.attendance.recorded", actor=actor, obj=r)
        else:
            before = audit.snapshot(r)
            r.clock_in, r.clock_out, r.note = clock_in, clock_out, note[:300] or r.note
            r.save()
            audit.record(action="hr.attendance.corrected", actor=actor, obj=r, before=before, after=audit.snapshot(r))
    return r


def open_vacancy(*, actor, company: Company, title: str, branch=None, description="", openings=1) -> Vacancy:
    rbac.require_perm(actor, RECRUIT, company.pk)
    if not (title or "").strip() or int(openings) < 1:
        raise ValidationFailure("A vacancy needs a title and at least one opening.", code="bad_vacancy")
    v = Vacancy.objects.unscoped().create(company=company, branch=branch, title=title.strip()[:150], description=description[:2000], openings=int(openings), created_by=actor)
    audit.record(action="hr.vacancy.opened", actor=actor, obj=v)
    return v


def close_vacancy(*, actor, vacancy: Vacancy) -> Vacancy:
    rbac.require_perm(actor, RECRUIT, vacancy.company_id)
    vacancy.status = "closed"
    vacancy.save(update_fields=["status", "updated_at"])
    audit.record(action="hr.vacancy.closed", actor=actor, obj=vacancy)
    return vacancy


def add_candidate(*, actor, vacancy: Vacancy, full_name: str, phone="", email="", notes="") -> Candidate:
    rbac.require_perm(actor, RECRUIT, vacancy.company_id)
    if vacancy.status != "open":
        raise Conflict("This vacancy is closed.", code="vacancy_closed")
    if not (full_name or "").strip():
        raise ValidationFailure("A candidate needs a name.", code="name_required")
    c = Candidate.objects.unscoped().create(vacancy=vacancy, full_name=full_name.strip()[:200], phone=phone[:40], email=email[:254], notes=notes[:1000])
    audit.record(action="hr.candidate.added", actor=actor, obj=c)
    return c


def move_candidate(*, actor, candidate: Candidate, stage: str, notes: str = "") -> Candidate:
    rbac.require_perm(actor, RECRUIT, candidate.vacancy.company_id)
    if stage not in STAGES:
        raise ValidationFailure("Unknown stage.", code="bad_stage")
    with transaction.atomic():
        c = Candidate.objects.unscoped().select_for_update().select_related("vacancy").get(pk=candidate.pk)
        if c.stage in ("hired", "rejected"):
            raise Conflict("This candidate's process has ended.", code="process_ended")
        if stage == "hired":
            hired = Candidate.objects.unscoped().filter(vacancy=c.vacancy, stage="hired").count()
            if hired >= c.vacancy.openings:
                raise Conflict("All openings on this vacancy are filled.", code="openings_filled")
        before = c.stage
        c.stage, c.notes = stage, notes[:1000] or c.notes
        c.save()
        audit.record(action="hr.candidate.moved", actor=actor, obj=c, extra={"from": before, "to": stage})
    return c


def save_course(*, actor, company: Company, name: str, provider="", valid_months=None) -> TrainingCourse:
    rbac.require_perm(actor, TRAINING, company.pk)
    if not (name or "").strip():
        raise ValidationFailure("A course needs a name.", code="name_required")
    try:
        with transaction.atomic():
            c = TrainingCourse.objects.unscoped().create(company=company, name=name.strip()[:150], provider=provider[:150], valid_months=valid_months)
            audit.record(action="hr.course.created", actor=actor, obj=c)
    except IntegrityError:
        raise Conflict("A course with that name exists.", code="duplicate_name") from None
    return c


def record_training(*, actor, employee: Employee, course: TrainingCourse, completed_on: date, certificate_ref="") -> TrainingRecord:
    rbac.require_perm(actor, TRAINING, employee.company_id, employee.branch_id)
    if course.company_id != employee.company_id:
        raise ValidationFailure("That course belongs to a different company.", code="course_company_mismatch")
    exp = add_months(completed_on, course.valid_months) if course.valid_months else None
    r = TrainingRecord.objects.unscoped().create(company_id=employee.company_id, branch_id=employee.branch_id, employee=employee, course=course, completed_on=completed_on,
                                                  expires_on=exp, certificate_ref=certificate_ref[:100], recorded_by=actor)
    audit.record(action="hr.training.recorded", actor=actor, obj=r)
    return r


def start_appraisal(*, actor, employee: Employee, period_label: str) -> Appraisal:
    rbac.require_perm(actor, APPRAISAL, employee.company_id, employee.branch_id)
    if not (period_label or "").strip():
        raise ValidationFailure("Name the review period.", code="period_required")
    try:
        with transaction.atomic():
            a = Appraisal.objects.unscoped().create(company_id=employee.company_id, branch_id=employee.branch_id, employee=employee, period_label=period_label.strip()[:40], reviewer=actor)
            audit.record(action="hr.appraisal.started", actor=actor, obj=a)
    except IntegrityError:
        raise Conflict("This person already has an appraisal for that period.", code="duplicate_period") from None
    return a


def write_appraisal(*, actor, appraisal: Appraisal, rating: int | None = None, strengths: str = "", improvements: str = "", submit: bool = False) -> Appraisal:
    rbac.require_perm(actor, APPRAISAL, appraisal.company_id, appraisal.branch_id)
    with transaction.atomic():
        a = Appraisal.objects.unscoped().select_for_update().get(pk=appraisal.pk)
        if a.status != "draft":
            raise Conflict("A submitted appraisal cannot be edited.", code="not_draft")
        if a.reviewer_id != actor.pk:
            raise PermissionFailure("Only the reviewer can write this appraisal.", code="not_reviewer")
        if rating is not None:
            if not 1 <= int(rating) <= 5:
                raise ValidationFailure("The rating is from 1 to 5.", code="bad_rating")
            a.rating = int(rating)
        a.strengths, a.improvements = strengths[:2000], improvements[:2000]
        if submit:
            if a.rating is None:
                raise ValidationFailure("Give a rating before submitting.", code="rating_required")
            a.status = "submitted"
        a.save()
        audit.record(action="hr.appraisal.submitted" if submit else "hr.appraisal.saved", actor=actor, obj=a)
    return a
