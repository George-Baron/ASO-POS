"""Recipe versions, work centres, routes and planned conversion cost."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of, row_of
from apps.core.exceptions import ValidationFailure
from apps.core.services import rbac
from apps.manufacturing.models import Bom, BomComponent, RouteStep, WorkCentre
from apps.manufacturing.services import boms as bom_svc
from apps.manufacturing.services import routing as svc

CO = OpenApiParameter("company", int, required=True)


class WorkCentreIn(serializers.Serializer):
    company = serializers.IntegerField()
    code = serializers.CharField(max_length=30)
    name = serializers.CharField(max_length=120)
    hourly_rate = serializers.CharField(max_length=30)
    hours_per_day = serializers.CharField(max_length=10, required=False, default="8")
    is_active = serializers.BooleanField(required=False, default=True)


class RouteStepIn(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    work_centre = serializers.IntegerField()
    setup_minutes = serializers.CharField(max_length=20, required=False, default="0")
    run_minutes_per_unit = serializers.CharField(max_length=20, required=False, default="0")


class RouteIn(serializers.Serializer):
    steps = RouteStepIn(many=True)


class ReviseComponentIn(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)
    scrap_percent = serializers.CharField(max_length=12, required=False, default="0")


class ReviseIn(serializers.Serializer):
    name = serializers.CharField(max_length=200, required=False)
    output_quantity = serializers.CharField(max_length=24, required=False)
    requires_quality_check = serializers.BooleanField(required=False)
    components = ReviseComponentIn(many=True, required=False)


def wc_dict(c: WorkCentre) -> dict:
    return {"id": c.pk, "code": c.code, "name": c.name, "hourly_rate": str(c.hourly_rate), "hours_per_day": str(c.hours_per_day), "is_active": c.is_active}


def step_dict(r: RouteStep) -> dict:
    return {"sequence": r.sequence, "name": r.name, "work_centre": r.work_centre_id, "work_centre_code": r.work_centre.code, "setup_minutes": str(r.setup_minutes),
            "run_minutes_per_unit": str(r.run_minutes_per_unit)}


def _bom(request, pk) -> Bom:
    b = Bom.objects.for_user(request.user).filter(pk=pk).first()
    if b is None:
        raise ValidationFailure("Unknown recipe.", code="unknown_bom")
    return b


class WorkCentresView(APIView):
    @extend_schema(operation_id="manufacturing_work_centres_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), "manufacturing.bom.view")
        return Response({"results": [wc_dict(x) for x in WorkCentre.objects.for_user(request.user).filter(company=c).order_by("code")]})

    @extend_schema(operation_id="manufacturing_work_centres_create", request=WorkCentreIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = WorkCentreIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], svc.MANAGE)
        return Response(wc_dict(svc.save_work_centre(actor=request.user, company=c, code=d["code"], name=d["name"], hourly_rate=d["hourly_rate"], hours_per_day=d["hours_per_day"])),
                        status=status.HTTP_201_CREATED)


class WorkCentreDetailView(APIView):
    @extend_schema(operation_id="manufacturing_work_centres_update", request=WorkCentreIn, responses={200: OpenApiTypes.OBJECT})
    def put(self, request, pk):
        b = WorkCentreIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], svc.MANAGE)
        centre = row_of(request, WorkCentre, pk, "work centre")
        return Response(wc_dict(svc.save_work_centre(actor=request.user, company=c, code=d["code"], name=d["name"], hourly_rate=d["hourly_rate"], hours_per_day=d["hours_per_day"],
                                                     centre=centre, is_active=d["is_active"])))


class ReviseView(APIView):
    @extend_schema(operation_id="manufacturing_boms_revise", request=ReviseIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        b = ReviseIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = dict(b.validated_data)
        comps = [bom_svc.ComponentIn(c["variant"], c["quantity"], c["scrap_percent"]) for c in d.pop("components")] if "components" in d else None
        new = bom_svc.revise_bom(actor=request.user, bom=_bom(request, pk), components=comps, **d)
        return Response({"id": new.pk, "code": new.code, "version": new.version, "is_active": new.is_active,
                         "components": [{"variant": c.variant_id, "quantity": str(c.quantity)} for c in BomComponent.objects.unscoped().filter(bom=new)]}, status=status.HTTP_201_CREATED)


class RouteView(APIView):
    @extend_schema(operation_id="manufacturing_route_get", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk):
        bom = _bom(request, pk)
        rbac.require_perm(request.user, "manufacturing.bom.view", bom.company_id)
        return Response({"bom": bom.pk, "version": bom.version, "steps": [step_dict(r) for r in RouteStep.objects.unscoped().filter(bom=bom).select_related("work_centre").order_by("sequence")]})

    @extend_schema(operation_id="manufacturing_route_set", request=RouteIn, responses={200: OpenApiTypes.OBJECT})
    def put(self, request, pk):
        b = RouteIn(data=request.data)
        b.is_valid(raise_exception=True)
        bom = _bom(request, pk)
        rows = svc.set_route(actor=request.user, bom=bom, steps=[svc.StepIn(s["name"], s["work_centre"], s["setup_minutes"], s["run_minutes_per_unit"]) for s in b.validated_data["steps"]])
        return Response({"bom": bom.pk, "steps": [{"sequence": r.sequence, "name": r.name, "work_centre": r.work_centre_id} for r in rows]})


class CostingView(APIView):
    @extend_schema(operation_id="manufacturing_costing", parameters=[OpenApiParameter("quantity", str, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk):
        bom = _bom(request, pk)
        rbac.require_perm(request.user, "manufacturing.bom.view", bom.company_id)
        return Response(svc.planned_conversion_cost(bom, request.query_params.get("quantity", "")))
