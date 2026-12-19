"""Quality endpoints: plans, inspections, non-conformances, corrective actions."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import branch_of, company_of, row_of
from apps.core.exceptions import ValidationFailure
from apps.quality.models import CorrectiveAction, Inspection, InspectionPlan, NonConformance
from apps.quality.services import inspections as ins_svc
from apps.quality.services import ncr as ncr_svc

CO = OpenApiParameter("company", int, required=True)
VIEW = "quality.inspection.view"


class _Co(serializers.Serializer):
    company = serializers.IntegerField()


class PlanIn(_Co):
    code = serializers.CharField(max_length=30)
    name = serializers.CharField(max_length=200)
    source_type = serializers.CharField(max_length=20, required=False, default="goods_receipt")
    variant = serializers.IntegerField(required=False, allow_null=True)
    criteria = serializers.ListField(child=serializers.DictField())
    is_active = serializers.BooleanField(required=False, default=True)


class InspectionIn(_Co):
    branch = serializers.IntegerField()
    plan = serializers.IntegerField()
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=30)
    source_type = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    source_id = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    batch = serializers.IntegerField(required=False, allow_null=True)
    supplier = serializers.IntegerField(required=False, allow_null=True)


class ResultIn(serializers.Serializer):
    results = serializers.DictField()
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    severity = serializers.CharField(max_length=10, required=False, default="minor")
    location = serializers.IntegerField(required=False, allow_null=True)


class NcrIn(_Co):
    branch = serializers.IntegerField()
    description = serializers.CharField(max_length=1000)
    severity = serializers.CharField(max_length=10, required=False, default="minor")
    variant = serializers.IntegerField(required=False, allow_null=True)
    supplier = serializers.IntegerField(required=False, allow_null=True)


class NcrCloseIn(serializers.Serializer):
    disposition = serializers.CharField(max_length=20)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class ActionIn(serializers.Serializer):
    description = serializers.CharField(max_length=500)
    owner_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    due_date = serializers.DateField(required=False, allow_null=True)


def plan_dict(p: InspectionPlan) -> dict:
    return {"id": p.pk, "code": p.code, "name": p.name, "source_type": p.source_type, "variant": p.variant_id, "criteria": p.criteria, "is_active": p.is_active}


def ins_dict(i: Inspection) -> dict:
    return {"id": i.pk, "reference": i.reference, "branch": i.branch_id, "plan": i.plan_id, "variant": i.variant_id, "quantity": f"{i.quantity:f}", "status": i.status,
            "source_type": i.source_type, "source_id": i.source_id, "supplier": i.supplier_id, "results": i.results, "hold_ref": i.hold_ref, "notes": i.notes}


def action_dict(a: CorrectiveAction) -> dict:
    return {"id": a.pk, "description": a.description, "owner_name": a.owner_name, "due_date": str(a.due_date) if a.due_date else None, "status": a.status,
            "done_by": a.done_by_id, "verified_by": a.verified_by_id}


def ncr_dict(n: NonConformance, with_actions=True) -> dict:
    d = {"id": n.pk, "reference": n.reference, "branch": n.branch_id, "inspection": n.inspection_id, "variant": n.variant_id, "supplier": n.supplier_id,
         "description": n.description, "severity": n.severity, "status": n.status, "disposition": n.disposition, "hold_ref": n.hold_ref}
    if with_actions:
        d["actions"] = [action_dict(a) for a in CorrectiveAction.objects.unscoped().filter(ncr=n).order_by("pk")]
    return d


class PlansView(APIView):
    @extend_schema(operation_id="quality_plans_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        return Response({"results": [plan_dict(p) for p in InspectionPlan.objects.unscoped().filter(company=c).order_by("code")]})

    @extend_schema(operation_id="quality_plans_create", request=PlanIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = PlanIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], ins_svc.PLAN)
        p = ins_svc.save_plan(actor=request.user, company=c, code=d["code"], name=d["name"], criteria=d["criteria"], source_type=d["source_type"], variant_id=d.get("variant"))
        return Response(plan_dict(p), status=status.HTTP_201_CREATED)


class PlanDetailView(APIView):
    @extend_schema(operation_id="quality_plans_update", request=PlanIn, responses={200: OpenApiTypes.OBJECT})
    def put(self, request, pk):
        b = PlanIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], ins_svc.PLAN)
        plan = row_of(request, InspectionPlan, pk, "plan")
        p = ins_svc.save_plan(actor=request.user, company=c, code=d["code"], name=d["name"], criteria=d["criteria"], source_type=d["source_type"], variant_id=d.get("variant"),
                              plan=plan, is_active=d["is_active"])
        return Response(plan_dict(p))


class InspectionsView(APIView):
    @extend_schema(operation_id="quality_inspections_list", parameters=[CO, OpenApiParameter("status", str, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        qs = Inspection.objects.for_user(request.user).filter(company=c).order_by("-pk")
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return Response({"results": [ins_dict(i) for i in qs[:300]]})

    @extend_schema(operation_id="quality_inspections_open", request=InspectionIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = InspectionIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], ins_svc.RECORD)
        br = branch_of(c, d["branch"])
        if br is None:
            raise ValidationFailure("Choose a branch.", code="bad_branch")
        plan = row_of(request, InspectionPlan, d["plan"], "plan")
        i = ins_svc.open_inspection(actor=request.user, company=c, branch=br, plan=plan, variant_id=d["variant"], quantity=d["quantity"], source_type=d["source_type"],
                                    source_id=d["source_id"], batch_id=d.get("batch"), supplier_id=d.get("supplier"))
        return Response(ins_dict(i), status=status.HTTP_201_CREATED)


class InspectionResultView(APIView):
    @extend_schema(operation_id="quality_inspections_result", request=ResultIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = ResultIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        ins = row_of(request, Inspection, pk, "inspection")
        i = ins_svc.record_result(actor=request.user, inspection=ins, results=d["results"], notes=d["notes"], severity=d["severity"], location_id=d.get("location"))
        return Response(ins_dict(i))


class NcrsView(APIView):
    @extend_schema(operation_id="quality_ncrs_list", parameters=[CO, OpenApiParameter("status", str, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        qs = NonConformance.objects.for_user(request.user).filter(company=c).order_by("-pk")
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return Response({"results": [ncr_dict(n) for n in qs[:300]]})

    @extend_schema(operation_id="quality_ncrs_create", request=NcrIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = NcrIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], ncr_svc.MANAGE)
        br = branch_of(c, d["branch"])
        if br is None:
            raise ValidationFailure("Choose a branch.", code="bad_branch")
        n = ncr_svc.raise_ncr(actor=request.user, company=c, branch=br, description=d["description"], severity=d["severity"], variant_id=d.get("variant"), supplier_id=d.get("supplier"))
        return Response(ncr_dict(n), status=status.HTTP_201_CREATED)


class NcrCloseView(APIView):
    @extend_schema(operation_id="quality_ncrs_close", request=NcrCloseIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = NcrCloseIn(data=request.data)
        b.is_valid(raise_exception=True)
        n = row_of(request, NonConformance, pk, "non-conformance")
        return Response(ncr_dict(ncr_svc.close_ncr(actor=request.user, ncr=n, disposition=b.validated_data["disposition"], note=b.validated_data["note"])))


class NcrActionsView(APIView):
    @extend_schema(operation_id="quality_ncrs_add_action", request=ActionIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = ActionIn(data=request.data)
        b.is_valid(raise_exception=True)
        n = row_of(request, NonConformance, pk, "non-conformance")
        a = ncr_svc.add_action(actor=request.user, ncr=n, **b.validated_data)
        return Response(action_dict(a), status=status.HTTP_201_CREATED)


class ActionStepView(APIView):
    step = "complete"

    @extend_schema(operation_id="quality_actions_step", request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, step):
        a = CorrectiveAction.objects.for_user(request.user).select_related("ncr").filter(pk=pk).first()
        if a is None:
            raise ValidationFailure("Unknown action.", code="unknown_action")
        fn = {"complete": ncr_svc.complete_action, "verify": ncr_svc.verify_action}.get(step)
        if fn is None:
            raise ValidationFailure("Unknown step.", code="unknown_step")
        return Response(action_dict(fn(actor=request.user, action=a)))
