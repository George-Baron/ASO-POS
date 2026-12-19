from __future__ import annotations

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of
from apps.datajobs.models import ImportJob, ImportRowError
from apps.datajobs.services import exports, imports

CO = OpenApiParameter("company", int, required=True)


class ImportIn(serializers.Serializer):
    company = serializers.IntegerField()
    kind = serializers.CharField()
    file = serializers.FileField()


def job_dict(j):
    return {"id": j.pk, "kind": j.kind, "filename": j.filename, "total": j.total, "created": j.created_rows, "skipped": j.skipped_rows, "errors": j.error_rows, "at": j.created_at.isoformat()}


class ImportsView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(operation_id="datajobs_imports_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company"), "datajobs.import.run", any_branch=True)
        return Response({"results": [job_dict(j) for j in ImportJob.objects.unscoped().filter(company=c).order_by("-id")[:100]]})

    @extend_schema(operation_id="datajobs_imports_run", request=ImportIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        s = ImportIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        c = company_of(request, d["company"], "datajobs.import.run", any_branch=True)
        f = d["file"]
        job = imports.run_import(actor=request.user, company=c, kind=d["kind"], filename=f.name, content=f.read(imports.MAX_BYTES + 1))
        return Response(job_dict(job), status=201)


class ImportErrorsView(APIView):
    @extend_schema(operation_id="datajobs_imports_errors", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk):
        j = ImportJob.objects.unscoped().filter(pk=pk).first()
        c = company_of(request, j.company_id if j else 0, "datajobs.import.run", any_branch=True)
        rows = ImportRowError.objects.unscoped().filter(job=j, job__company=c).order_by("row_no")[:500]
        return Response({"results": [{"row": e.row_no, "code": e.code, "message": e.message, "values": e.raw} for e in rows]})


class TemplateView(APIView):
    @extend_schema(operation_id="datajobs_template", parameters=[CO, OpenApiParameter("kind", str, required=True)], responses={200: OpenApiTypes.BINARY})
    def get(self, request):
        company_of(request, request.query_params.get("company"), "datajobs.import.run", any_branch=True)
        r = HttpResponse(imports.template(request.query_params.get("kind", "")), content_type="text/csv")
        r["Content-Disposition"] = f'attachment; filename="{request.query_params.get("kind")}-template.csv"'
        return r


class ExportView(APIView):
    @extend_schema(operation_id="datajobs_export", parameters=[CO, OpenApiParameter("kind", str, required=True)], responses={200: OpenApiTypes.BINARY})
    def get(self, request):
        c = company_of(request, request.query_params.get("company"), "datajobs.export.run", any_branch=True)
        kind = request.query_params.get("kind", "")
        r = HttpResponse(exports.export_csv(actor=request.user, company=c, kind=kind), content_type="text/csv")
        r["Content-Disposition"] = f'attachment; filename="{kind}.csv"'
        r["X-Content-Type-Options"] = "nosniff"
        return r
