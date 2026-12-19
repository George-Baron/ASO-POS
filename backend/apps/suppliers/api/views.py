"""Supplier management endpoints."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of, row_of
from apps.core.exceptions import NotFound, ValidationFailure
from apps.purchasing.models import Supplier
from apps.quality.models import InspectionPlan
from apps.suppliers.models import SupplierContract, SupplierDocument, SupplierProfile
from apps.suppliers.selectors import scorecard as sc
from apps.suppliers.services import onboarding as svc

CO = OpenApiParameter("company", int, required=True)
VIEW = "suppliers.profile.view"


class _Co(serializers.Serializer):
    company = serializers.IntegerField()


class ProfileIn(_Co):
    supplier = serializers.IntegerField()
    contact_person = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    tax_id = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    category = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class SupplierDocIn(serializers.Serializer):
    doc_type = serializers.CharField(max_length=60)
    number = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    issued_on = serializers.DateField(required=False, allow_null=True)
    expires_on = serializers.DateField(required=False, allow_null=True)
    document_id = serializers.IntegerField(required=False, allow_null=True)


class SupplierContractIn(serializers.Serializer):
    reference = serializers.CharField(max_length=60)
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True)
    terms = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    value = serializers.CharField(max_length=30, required=False, allow_null=True)
    document_id = serializers.IntegerField(required=False, allow_null=True)


class SupplierReasonIn(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class InspectReceiptIn(serializers.Serializer):
    plan = serializers.IntegerField()


def _doc(d):
    return {"id": d.pk, "doc_type": d.doc_type, "number": d.number, "issued_on": str(d.issued_on) if d.issued_on else None,
            "expires_on": str(d.expires_on) if d.expires_on else None, "document_id": d.document_id}


def _contract(c):
    return {"id": c.pk, "reference": c.reference, "start_date": str(c.start_date), "end_date": str(c.end_date) if c.end_date else None, "terms": c.terms,
            "value": str(c.value) if c.value is not None else None}


def _profile(p, deep=False):
    d = {"id": p.pk, "supplier": p.supplier_id, "supplier_name": p.supplier.name, "supplier_code": p.supplier.code, "status": p.status, "contact_person": p.contact_person,
         "tax_id": p.tax_id, "category": p.category, "notes": p.notes, "submitted_by": p.submitted_by_id, "approved_by": p.approved_by_id, "suspended_reason": p.suspended_reason}
    if deep:
        d["documents"] = [_doc(x) for x in SupplierDocument.objects.unscoped().filter(profile=p).order_by("pk")]
        d["contracts"] = [_contract(x) for x in SupplierContract.objects.unscoped().filter(profile=p).order_by("pk")]
    return d


def _get(request, pk) -> SupplierProfile:
    p = SupplierProfile.objects.for_user(request.user).select_related("supplier").filter(pk=pk).first()
    if p is None:
        raise NotFound("Unknown supplier profile.")
    return p


class ProfilesView(APIView):
    @extend_schema(operation_id="suppliers_profiles_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        return Response({"results": [_profile(p) for p in SupplierProfile.objects.for_user(request.user).filter(company=c).select_related("supplier").order_by("supplier__name")]})

    @extend_schema(operation_id="suppliers_profiles_start", request=ProfileIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = ProfileIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], svc.MANAGE)
        s = Supplier.objects.unscoped().filter(pk=d["supplier"], company=c).first()
        if s is None:
            raise ValidationFailure("Unknown supplier.", code="unknown_supplier")
        p = svc.start_profile(actor=request.user, company=c, supplier=s, contact_person=d["contact_person"], tax_id=d["tax_id"], category=d["category"], notes=d["notes"])
        return Response(_profile(SupplierProfile.objects.unscoped().select_related("supplier").get(pk=p.pk)), status=status.HTTP_201_CREATED)


class ProfileDetailView(APIView):
    @extend_schema(operation_id="suppliers_profiles_detail", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk):
        p = _get(request, pk)
        from apps.core.services import rbac
        rbac.require_perm(request.user, VIEW, p.company_id)
        return Response(_profile(p, deep=True))


class ProfileDocsView(APIView):
    @extend_schema(operation_id="suppliers_documents_add", request=SupplierDocIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = SupplierDocIn(data=request.data)
        b.is_valid(raise_exception=True)
        return Response(_doc(svc.add_document(actor=request.user, profile=_get(request, pk), **b.validated_data)), status=status.HTTP_201_CREATED)


class ProfileContractsView(APIView):
    @extend_schema(operation_id="suppliers_contracts_add", request=SupplierContractIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = SupplierContractIn(data=request.data)
        b.is_valid(raise_exception=True)
        return Response(_contract(svc.add_contract(actor=request.user, profile=_get(request, pk), **b.validated_data)), status=status.HTTP_201_CREATED)


class ProfileStepView(APIView):
    @extend_schema(operation_id="suppliers_profiles_step", request=SupplierReasonIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, step):
        p = _get(request, pk)
        if step == "submit":
            r = svc.submit(actor=request.user, profile=p)
        elif step == "approve":
            r = svc.approve(actor=request.user, profile=p)
        elif step == "suspend":
            b = SupplierReasonIn(data=request.data)
            b.is_valid(raise_exception=True)
            r = svc.suspend(actor=request.user, profile=p, reason=b.validated_data["reason"])
        else:
            raise ValidationFailure("Unknown step.", code="unknown_step")
        return Response(_profile(SupplierProfile.objects.unscoped().select_related("supplier").get(pk=r.pk), deep=True))


class ScorecardView(APIView):
    @extend_schema(operation_id="suppliers_scorecard", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, supplier_id):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        if not Supplier.objects.unscoped().filter(pk=supplier_id, company=c).exists():
            raise NotFound("Unknown supplier.")
        return Response(sc.scorecard(c.pk, supplier_id))


class ExpiringDocsView(APIView):
    @extend_schema(operation_id="suppliers_expiring_documents", parameters=[CO, OpenApiParameter("days", int, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        return Response({"results": sc.expiring_documents(c.pk, int(request.query_params.get("days", 30) or 30))})


class InspectReceiptView(APIView):
    @extend_schema(operation_id="suppliers_inspect_receipt", request=InspectReceiptIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, receipt_id):
        b = InspectReceiptIn(data=request.data)
        b.is_valid(raise_exception=True)
        plan = row_of(request, InspectionPlan, b.validated_data["plan"], "plan")
        rows = svc.inspect_receipt(actor=request.user, receipt_id=receipt_id, plan=plan)
        return Response({"results": [{"id": i.pk, "reference": i.reference, "variant": i.variant_id, "status": i.status} for i in rows]}, status=status.HTTP_201_CREATED)
