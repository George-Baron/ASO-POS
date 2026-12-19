"""Report builder endpoints: measures, ad-hoc runs, exports, saved definitions and schedules."""
from __future__ import annotations

from datetime import date

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of
from apps.core.exceptions import ValidationFailure
from apps.reports.models import ReportDefinition, ReportSchedule
from apps.reports.services import builder as b

CO = OpenApiParameter("company", int, required=True)


class DefinitionIn(serializers.Serializer):
    company = serializers.IntegerField()
    name = serializers.CharField(max_length=120)
    metric = serializers.CharField(max_length=40)
    group_by = serializers.CharField(max_length=20)
    period_kind = serializers.CharField(max_length=20, required=False, default="this_month")
    date_from = serializers.DateField(required=False, allow_null=True)
    date_to = serializers.DateField(required=False, allow_null=True)
    branch = serializers.IntegerField(required=False, allow_null=True)


class ReportScheduleIn(serializers.Serializer):
    definition = serializers.IntegerField()
    frequency = serializers.CharField(max_length=10)
    first_run = serializers.DateField()
    file_format = serializers.CharField(max_length=5, required=False, default="xlsx")


def _out(result: dict, fmt: str):
    if not fmt or fmt == "json":
        return Response(result)
    if fmt not in b.EXPORTS:
        raise ValidationFailure("Choose json, csv, xlsx or pdf.", code="bad_format")
    fn, ctype = b.EXPORTS[fmt]
    r = HttpResponse(fn(result), content_type=ctype)
    r["Content-Disposition"] = f'attachment; filename="report-{result["metric"]}.{fmt}"'
    return r


def _date(v, name):
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValidationFailure(f"{name} must be a date (YYYY-MM-DD).", code="bad_dates") from None


class MetricsView(APIView):
    @extend_schema(operation_id="builder_metrics", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), "reports.builder.manage", any_branch=True)
        return Response({"results": b.catalogue(request.user, c.pk)})


class RunView(APIView):
    @extend_schema(operation_id="builder_run", parameters=[CO, OpenApiParameter("metric", str), OpenApiParameter("group_by", str), OpenApiParameter("date_from", str), OpenApiParameter("date_to", str),
                                                           OpenApiParameter("branch", int, required=False), OpenApiParameter("format", str, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        q = request.query_params
        c = company_of(request, q.get("company", ""), "reports.builder.manage", any_branch=True)
        res = b.run_report(request.user, c.pk, q.get("metric", ""), q.get("group_by", ""), _date(q.get("date_from"), "From"), _date(q.get("date_to"), "To"), int(q["branch"]) if q.get("branch") else None)
        return _out(res, q.get("format", ""))


class DefinitionsView(APIView):
    @extend_schema(operation_id="builder_definitions_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), "reports.builder.manage", any_branch=True)
        return Response({"results": [{"id": d.pk, "name": d.name, "metric": d.metric, "group_by": d.group_by, "period_kind": d.period_kind, "date_from": str(d.date_from) if d.date_from else None,
                                      "date_to": str(d.date_to) if d.date_to else None, "branch": d.branch_id} for d in ReportDefinition.objects.unscoped().filter(company=c).order_by("name")]})

    @extend_schema(operation_id="builder_definitions_save", request=DefinitionIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        s = DefinitionIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        c = company_of(request, d["company"], "reports.builder.manage", any_branch=True)
        r = b.save_definition(actor=request.user, company=c, name=d["name"], metric=d["metric"], group_by=d["group_by"], period_kind=d["period_kind"], date_from=d.get("date_from"),
                              date_to=d.get("date_to"), branch_id=d.get("branch"))
        return Response({"id": r.pk, "name": r.name}, status=status.HTTP_201_CREATED)


class DefinitionRunView(APIView):
    @extend_schema(operation_id="builder_definition_run", parameters=[OpenApiParameter("format", str, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk):
        d = b.get_definition(request.user, pk)
        return _out(b.run_definition(request.user, d), request.query_params.get("format", ""))


class SchedulesView(APIView):
    @extend_schema(operation_id="builder_schedules_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), "reports.builder.manage", any_branch=True)
        return Response({"results": [{"id": s.pk, "definition": s.definition_id, "definition_name": s.definition.name, "frequency": s.frequency, "file_format": s.file_format, "next_run": str(s.next_run),
                                      "last_run_at": s.last_run_at.isoformat() if s.last_run_at else None, "last_document": s.last_document_id, "last_error": s.last_error}
                                     for s in ReportSchedule.objects.unscoped().filter(company=c).select_related("definition").order_by("next_run")]})

    @extend_schema(operation_id="builder_schedules_create", request=ReportScheduleIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        s = ReportScheduleIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        s2 = b.schedule(actor=request.user, definition=b.get_definition(request.user, d["definition"]), frequency=d["frequency"], first_run=d["first_run"], file_format=d["file_format"])
        return Response({"id": s2.pk, "next_run": str(s2.next_run)}, status=status.HTTP_201_CREATED)
