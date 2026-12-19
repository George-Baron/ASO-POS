"""HR endpoints. Everything here is gated by an hr.* permission; none of it returns pay or bank details."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of, row_of
from apps.core.exceptions import NotFound, ValidationFailure
from apps.core.services import rbac
from apps.hr.models import (
    Appraisal,
    AttendanceRecord,
    Candidate,
    LeaveRequest,
    LeaveType,
    TrainingCourse,
    TrainingRecord,
    Vacancy,
)
from apps.hr.services import leave as lv
from apps.hr.services import people as pp

CO = OpenApiParameter("company", int, required=True)


class _Co(serializers.Serializer):
    company = serializers.IntegerField()


class ClockIn(serializers.Serializer):
    employee = serializers.IntegerField()
    work_date = serializers.DateField()
    clock_in = serializers.DateTimeField()
    clock_out = serializers.DateTimeField(required=False, allow_null=True)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class LeaveTypeIn(_Co):
    name = serializers.CharField(max_length=80)
    days_per_year = serializers.CharField(max_length=10)
    is_paid = serializers.BooleanField(required=False, default=True)


class LeaveReqIn(serializers.Serializer):
    employee = serializers.IntegerField()
    leave_type = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    days = serializers.CharField(max_length=10)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class VacancyIn(_Co):
    title = serializers.CharField(max_length=150)
    description = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    openings = serializers.IntegerField(min_value=1, required=False, default=1)
    branch = serializers.IntegerField(required=False, allow_null=True)


class CandidateIn(serializers.Serializer):
    full_name = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    email = serializers.CharField(max_length=254, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class StageIn(serializers.Serializer):
    stage = serializers.CharField(max_length=12)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class CourseIn(_Co):
    name = serializers.CharField(max_length=150)
    provider = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    valid_months = serializers.IntegerField(required=False, allow_null=True)


class TrainingIn(serializers.Serializer):
    employee = serializers.IntegerField()
    course = serializers.IntegerField()
    completed_on = serializers.DateField()
    certificate_ref = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class AppraisalStartIn(serializers.Serializer):
    employee = serializers.IntegerField()
    period_label = serializers.CharField(max_length=40)


class AppraisalWriteIn(serializers.Serializer):
    rating = serializers.IntegerField(required=False, allow_null=True)
    strengths = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    improvements = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    submit = serializers.BooleanField(required=False, default=False)


def _names(user, company_id):
    from apps.payroll.models import Employee
    return dict(Employee.objects.for_user(user).filter(company_id=company_id).values_list("pk", "full_name"))


class DirectoryView(APIView):
    @extend_schema(operation_id="hr_directory", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), pp.DIRECTORY)
        return Response({"results": [{**r, "start_date": str(r["start_date"])} for r in pp.directory(request.user, c.pk)]})


class AttendanceView(APIView):
    @extend_schema(operation_id="hr_attendance_list", parameters=[CO, OpenApiParameter("date", str, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), pp.ATTENDANCE)
        qs = AttendanceRecord.objects.for_user(request.user).filter(company=c).select_related("employee").order_by("-work_date", "employee__full_name")
        if request.query_params.get("date"):
            qs = qs.filter(work_date=request.query_params["date"])
        return Response({"results": [{"id": r.pk, "employee": r.employee_id, "employee_name": r.employee.full_name, "work_date": str(r.work_date), "clock_in": r.clock_in.isoformat(),
                                      "clock_out": r.clock_out.isoformat() if r.clock_out else None, "hours": f"{((r.clock_out - r.clock_in).total_seconds() / 3600):.2f}" if r.clock_out else None,
                                      "note": r.note} for r in qs[:300]]})

    @extend_schema(operation_id="hr_attendance_clock", request=ClockIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        b = ClockIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        e = pp.employee_for(request.user, pp.ATTENDANCE, d["employee"])
        r = pp.clock(actor=request.user, employee=e, work_date=d["work_date"], clock_in=d["clock_in"], clock_out=d.get("clock_out"), note=d["note"])
        return Response({"id": r.pk, "work_date": str(r.work_date)})


def _lt(t: LeaveType) -> dict:
    return {"id": t.pk, "name": t.name, "days_per_year": str(t.days_per_year), "is_paid": t.is_paid, "is_active": t.is_active}


class LeaveTypesView(APIView):
    @extend_schema(operation_id="hr_leave_types_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), lv.REQUEST)
        return Response({"results": [_lt(t) for t in LeaveType.objects.for_user(request.user).filter(company=c).order_by("name")]})

    @extend_schema(operation_id="hr_leave_types_create", request=LeaveTypeIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = LeaveTypeIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], lv.MANAGE)
        return Response(_lt(lv.save_type(actor=request.user, company=c, name=d["name"], days_per_year=d["days_per_year"], is_paid=d["is_paid"])), status=status.HTTP_201_CREATED)


def _req(r: LeaveRequest, names) -> dict:
    return {"id": r.pk, "employee": r.employee_id, "employee_name": names.get(r.employee_id, ""), "leave_type": r.leave_type_id, "start_date": str(r.start_date),
            "end_date": str(r.end_date), "days": str(r.days), "status": r.status, "reason": r.reason}


class LeaveRequestsView(APIView):
    @extend_schema(operation_id="hr_leave_requests_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), lv.REQUEST)
        names = _names(request.user, c.pk)
        return Response({"results": [_req(r, names) for r in LeaveRequest.objects.for_user(request.user).filter(company=c).order_by("-pk")[:300]]})

    @extend_schema(operation_id="hr_leave_requests_create", request=LeaveReqIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = LeaveReqIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        e = pp.employee_for(request.user, lv.REQUEST, d["employee"])
        t = row_of(request, LeaveType, d["leave_type"], "leave type")
        r = lv.request_leave(actor=request.user, employee=e, leave_type=t, start_date=d["start_date"], end_date=d["end_date"], days=d["days"], reason=d["reason"])
        return Response(_req(r, {e.pk: e.full_name}), status=status.HTTP_201_CREATED)


class LeaveCancelView(APIView):
    @extend_schema(operation_id="hr_leave_requests_cancel", request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        r = LeaveRequest.objects.for_user(request.user).filter(pk=pk).first()
        if r is None:
            raise NotFound("Unknown request.")
        return Response(_req(lv.cancel_leave(actor=request.user, request=r), {}))


class LeaveBalanceView(APIView):
    @extend_schema(operation_id="hr_leave_balance", parameters=[CO, OpenApiParameter("employee", int, required=True), OpenApiParameter("year", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), lv.REQUEST)
        e = pp.employee_for(request.user, lv.REQUEST, request.query_params.get("employee", 0))
        year = int(request.query_params.get("year", 0) or 0)
        return Response({"results": [{"leave_type": t.pk, "name": t.name, **lv.balance(e, t, year)} for t in LeaveType.objects.for_user(request.user).filter(company=c, is_active=True)]})


class VacanciesView(APIView):
    @extend_schema(operation_id="hr_vacancies_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), pp.RECRUIT)
        out = []
        for v in Vacancy.objects.for_user(request.user).filter(company=c).order_by("-pk"):
            cands = Candidate.objects.unscoped().filter(vacancy=v).order_by("pk")
            out.append({"id": v.pk, "title": v.title, "description": v.description, "openings": v.openings, "status": v.status,
                        "candidates": [{"id": x.pk, "full_name": x.full_name, "phone": x.phone, "email": x.email, "stage": x.stage, "notes": x.notes} for x in cands]})
        return Response({"results": out})

    @extend_schema(operation_id="hr_vacancies_create", request=VacancyIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = VacancyIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], pp.RECRUIT)
        from apps.core.api.lite import branch_of
        v = pp.open_vacancy(actor=request.user, company=c, title=d["title"], branch=branch_of(c, d.get("branch")), description=d["description"], openings=d["openings"])
        return Response({"id": v.pk, "title": v.title, "status": v.status}, status=status.HTTP_201_CREATED)


class VacancyCandidatesView(APIView):
    @extend_schema(operation_id="hr_candidates_add", request=CandidateIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = CandidateIn(data=request.data)
        b.is_valid(raise_exception=True)
        v = row_of(request, Vacancy, pk, "vacancy")
        c = pp.add_candidate(actor=request.user, vacancy=v, **b.validated_data)
        return Response({"id": c.pk, "stage": c.stage}, status=status.HTTP_201_CREATED)


class CandidateStageView(APIView):
    @extend_schema(operation_id="hr_candidates_move", request=StageIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = StageIn(data=request.data)
        b.is_valid(raise_exception=True)
        c = Candidate.objects.for_user(request.user).select_related("vacancy").filter(pk=pk).first()
        if c is None:
            raise NotFound("Unknown candidate.")
        c = pp.move_candidate(actor=request.user, candidate=c, stage=b.validated_data["stage"], notes=b.validated_data["notes"])
        return Response({"id": c.pk, "stage": c.stage})


class VacancyCloseView(APIView):
    @extend_schema(operation_id="hr_vacancies_close", request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        v = pp.close_vacancy(actor=request.user, vacancy=row_of(request, Vacancy, pk, "vacancy"))
        return Response({"id": v.pk, "status": v.status})


class TrainingView(APIView):
    @extend_schema(operation_id="hr_training_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), pp.TRAINING)
        names = _names(request.user, c.pk)
        return Response({"courses": [{"id": x.pk, "name": x.name, "provider": x.provider, "valid_months": x.valid_months} for x in TrainingCourse.objects.for_user(request.user).filter(company=c).order_by("name")],
                         "records": [{"id": r.pk, "employee": r.employee_id, "employee_name": names.get(r.employee_id, ""), "course": r.course_id, "completed_on": str(r.completed_on),
                                      "expires_on": str(r.expires_on) if r.expires_on else None, "certificate_ref": r.certificate_ref}
                                     for r in TrainingRecord.objects.for_user(request.user).filter(company=c).order_by("-completed_on")[:300]]})

    @extend_schema(operation_id="hr_training_course_create", request=CourseIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = CourseIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], pp.TRAINING)
        x = pp.save_course(actor=request.user, company=c, name=d["name"], provider=d["provider"], valid_months=d.get("valid_months"))
        return Response({"id": x.pk, "name": x.name}, status=status.HTTP_201_CREATED)


class TrainingRecordView(APIView):
    @extend_schema(operation_id="hr_training_record", request=TrainingIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = TrainingIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        e = pp.employee_for(request.user, pp.TRAINING, d["employee"])
        r = pp.record_training(actor=request.user, employee=e, course=row_of(request, TrainingCourse, d["course"], "course"), completed_on=d["completed_on"], certificate_ref=d["certificate_ref"])
        return Response({"id": r.pk, "expires_on": str(r.expires_on) if r.expires_on else None}, status=status.HTTP_201_CREATED)


def _ap(a: Appraisal, names) -> dict:
    return {"id": a.pk, "employee": a.employee_id, "employee_name": names.get(a.employee_id, ""), "period_label": a.period_label, "reviewer": a.reviewer_id, "rating": a.rating,
            "strengths": a.strengths, "improvements": a.improvements, "status": a.status}


class AppraisalsView(APIView):
    @extend_schema(operation_id="hr_appraisals_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), pp.APPRAISAL)
        names = _names(request.user, c.pk)
        return Response({"results": [_ap(a, names) for a in Appraisal.objects.for_user(request.user).filter(company=c).order_by("-pk")[:300]]})

    @extend_schema(operation_id="hr_appraisals_start", request=AppraisalStartIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = AppraisalStartIn(data=request.data)
        b.is_valid(raise_exception=True)
        e = pp.employee_for(request.user, pp.APPRAISAL, b.validated_data["employee"])
        return Response(_ap(pp.start_appraisal(actor=request.user, employee=e, period_label=b.validated_data["period_label"]), {e.pk: e.full_name}), status=status.HTTP_201_CREATED)


class AppraisalWriteView(APIView):
    @extend_schema(operation_id="hr_appraisals_write", request=AppraisalWriteIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = AppraisalWriteIn(data=request.data)
        b.is_valid(raise_exception=True)
        a = Appraisal.objects.for_user(request.user).filter(pk=pk).first()
        if a is None:
            raise ValidationFailure("Unknown appraisal.", code="unknown_appraisal")
        rbac.require_perm(request.user, pp.APPRAISAL, a.company_id, a.branch_id)
        return Response(_ap(pp.write_appraisal(actor=request.user, appraisal=a, **b.validated_data), {}))
