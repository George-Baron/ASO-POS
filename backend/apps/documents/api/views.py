"""Document library endpoints."""
from __future__ import annotations

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import branch_of, company_of
from apps.core.exceptions import NotFound, ValidationFailure
from apps.documents.models import Document, DocumentVersion, RetentionRule
from apps.documents.services import library as svc

CO = OpenApiParameter("company", int, required=True)


class UploadIn(serializers.Serializer):
    company = serializers.IntegerField()
    file = serializers.FileField()
    title = serializers.CharField(max_length=200)
    category = serializers.CharField(max_length=60)
    branch = serializers.IntegerField(required=False, allow_null=True)
    allowed_roles = serializers.CharField(required=False, allow_blank=True, default="")  # comma-separated role ids
    linked_type = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    linked_id = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    document = serializers.IntegerField(required=False, allow_null=True)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class RetentionIn(serializers.Serializer):
    company = serializers.IntegerField()
    category = serializers.CharField(max_length=60)
    retain_days = serializers.IntegerField(min_value=1)


def doc_dict(d: Document) -> dict:
    v = DocumentVersion.objects.unscoped().filter(document=d, version_no=d.current_version).values("filename", "size", "sha256", "created_at").first() or {}
    return {"id": d.pk, "title": d.title, "category": d.category, "branch": d.branch_id, "linked_type": d.linked_type, "linked_id": d.linked_id, "allowed_roles": d.allowed_role_ids,
            "version": d.current_version, "retention_until": str(d.retention_until) if d.retention_until else None, "filename": v.get("filename", ""), "size": v.get("size", 0),
            "sha256": v.get("sha256", ""), "updated_at": d.updated_at.isoformat()}


class DocumentsView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(operation_id="documents_list", parameters=[CO, OpenApiParameter("category", str, required=False), OpenApiParameter("linked_type", str, required=False),
                                                              OpenApiParameter("linked_id", str, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), svc.VIEW, any_branch=True)
        q = request.query_params
        return Response({"results": [doc_dict(d) for d in svc.visible_documents(request.user, c.pk, category=q.get("category", ""), linked_type=q.get("linked_type", ""), linked_id=q.get("linked_id", ""))]})

    @extend_schema(operation_id="documents_upload", request={"multipart/form-data": UploadIn}, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = UploadIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], svc.UPLOAD)
        try:
            roles = [int(x) for x in d["allowed_roles"].split(",") if x.strip()]
        except ValueError:
            raise ValidationFailure("Roles must be numbers separated by commas.", code="bad_roles") from None
        existing = None
        if d.get("document"):
            existing = Document.objects.unscoped().filter(pk=d["document"], company=c).first()
            if existing is None:
                raise NotFound("Unknown document.")
        doc = svc.upload(actor=request.user, company=c, title=d["title"], category=d["category"], filename=d["file"].name, content=d["file"].read(), branch=branch_of(c, d.get("branch")),
                         allowed_role_ids=roles, linked_type=d["linked_type"], linked_id=d["linked_id"], document=existing, note=d["note"])
        return Response(doc_dict(doc), status=status.HTTP_201_CREATED)


class DocumentDownloadView(APIView):
    @extend_schema(operation_id="documents_download", parameters=[OpenApiParameter("version", int, required=False)], responses={200: OpenApiTypes.BINARY})
    def get(self, request, pk):
        doc = Document.objects.unscoped().filter(pk=pk).first()
        if doc is None:
            raise NotFound("Unknown document.")
        v = svc.get_version(request.user, doc, int(request.query_params["version"]) if request.query_params.get("version") else None)
        r = HttpResponse(bytes(v.content), content_type=v.content_type)
        r["Content-Disposition"] = f'attachment; filename="{v.filename.replace(chr(34), "")}"'
        r["X-Content-Type-Options"] = "nosniff"
        return r


class DocumentDetailView(APIView):
    @extend_schema(operation_id="documents_delete", responses={200: OpenApiTypes.OBJECT})
    def delete(self, request, pk):
        doc = Document.objects.unscoped().filter(pk=pk).first()
        if doc is None:
            raise NotFound("Unknown document.")
        svc.require_visible(request.user, doc)
        svc.delete(actor=request.user, doc=doc)
        return Response({"id": pk, "deleted": True})

    @extend_schema(operation_id="documents_versions", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk):
        doc = Document.objects.unscoped().filter(pk=pk).first()
        if doc is None:
            raise NotFound("Unknown document.")
        svc.require_visible(request.user, doc)
        return Response({**doc_dict(doc), "versions": [{"version": v.version_no, "filename": v.filename, "size": v.size, "sha256": v.sha256, "note": v.note, "uploaded_by": v.uploaded_by_id,
                                                         "at": v.created_at.isoformat()} for v in DocumentVersion.objects.unscoped().filter(document=doc).order_by("-version_no")]})


class RetentionView(APIView):
    @extend_schema(operation_id="documents_retention_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), svc.VIEW)
        return Response({"results": [{"id": r.pk, "category": r.category, "retain_days": r.retain_days} for r in RetentionRule.objects.unscoped().filter(company=c).order_by("category")]})

    @extend_schema(operation_id="documents_retention_save", request=RetentionIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        b = RetentionIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], svc.RETENTION)
        r = svc.save_retention_rule(actor=request.user, company=c, category=d["category"], retain_days=d["retain_days"])
        return Response({"id": r.pk, "category": r.category, "retain_days": r.retain_days})
