"""Maintenance endpoints."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of, row_of
from apps.core.exceptions import ValidationFailure
from apps.maintenance.models import PreventiveSchedule, WorkOrder
from apps.maintenance.services import work as svc

CO = OpenApiParameter("company", int, required=True)
VIEW = "maintenance.asset.view"


class _Co(serializers.Serializer):
    company = serializers.IntegerField()


class WorkOrderIn(_Co):
    asset = serializers.IntegerField()
    description = serializers.CharField(max_length=1000)
    due_date = serializers.DateField(required=False, allow_null=True)
    assigned_to = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")


class WorkOrderStepIn(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    assigned_to = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    outcome = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    labour_cost = serializers.CharField(max_length=30, required=False, default="0")
    parts_cost = serializers.CharField(max_length=30, required=False, default="0")
    downtime_hours = serializers.CharField(max_length=30, required=False, default="0")


class ScheduleIn(_Co):
    asset = serializers.IntegerField()
    name = serializers.CharField(max_length=200)
    interval_days = serializers.IntegerField(min_value=1)
    first_due = serializers.DateField()


def wo_dict(w: WorkOrder) -> dict:
    return {"id": w.pk, "reference": w.reference, "asset": w.asset_id, "asset_code": w.asset.code, "asset_name": w.asset.name, "kind": w.kind, "description": w.description,
            "status": w.status, "due_date": str(w.due_date) if w.due_date else None, "assigned_to": w.assigned_to, "completed_on": str(w.completed_on) if w.completed_on else None,
            "labour_cost": str(w.labour_cost), "parts_cost": str(w.parts_cost), "downtime_hours": str(w.downtime_hours), "outcome": w.outcome}


def sch_dict(s: PreventiveSchedule) -> dict:
    return {"id": s.pk, "asset": s.asset_id, "asset_code": s.asset.code, "name": s.name, "interval_days": s.interval_days, "next_due": str(s.next_due), "is_active": s.is_active}


def _wo(request, pk) -> WorkOrder:
    w = row_of(request, WorkOrder, pk, "work order")
    return WorkOrder.objects.unscoped().select_related("asset").get(pk=w.pk)


class WorkOrdersView(APIView):
    @extend_schema(operation_id="maintenance_orders_list", parameters=[CO, OpenApiParameter("status", str, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        qs = WorkOrder.objects.for_user(request.user).filter(company=c).select_related("asset").order_by("-pk")
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return Response({"results": [wo_dict(w) for w in qs[:300]]})

    @extend_schema(operation_id="maintenance_orders_create", request=WorkOrderIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = WorkOrderIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], svc.ORDERS)
        w = svc.create_order(actor=request.user, company=c, asset_id=d["asset"], description=d["description"], due_date=d.get("due_date"), assigned_to=d["assigned_to"])
        return Response(wo_dict(WorkOrder.objects.unscoped().select_related("asset").get(pk=w.pk)), status=status.HTTP_201_CREATED)


class WorkOrderStepView(APIView):
    @extend_schema(operation_id="maintenance_orders_step", request=WorkOrderStepIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, step):
        b = WorkOrderStepIn(data=request.data)
        b.is_valid(raise_exception=True)
        d, w = b.validated_data, _wo(request, pk)
        if step == "start":
            r = svc.start(actor=request.user, order=w, assigned_to=d["assigned_to"])
        elif step == "complete":
            r = svc.complete(actor=request.user, order=w, outcome=d["outcome"], labour_cost=d["labour_cost"], parts_cost=d["parts_cost"], downtime_hours=d["downtime_hours"])
        elif step == "cancel":
            r = svc.cancel(actor=request.user, order=w, reason=d["reason"])
        else:
            raise ValidationFailure("Unknown step.", code="unknown_step")
        return Response(wo_dict(_wo(request, r.pk)))


class SchedulesView(APIView):
    @extend_schema(operation_id="maintenance_schedules_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), VIEW)
        return Response({"results": [sch_dict(s) for s in PreventiveSchedule.objects.for_user(request.user).filter(company=c).select_related("asset").order_by("next_due")]})

    @extend_schema(operation_id="maintenance_schedules_create", request=ScheduleIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = ScheduleIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], svc.SCHEDULES)
        s = svc.create_schedule(actor=request.user, company=c, asset_id=d["asset"], name=d["name"], interval_days=d["interval_days"], first_due=d["first_due"])
        return Response(sch_dict(PreventiveSchedule.objects.unscoped().select_related("asset").get(pk=s.pk)), status=status.HTTP_201_CREATED)


class GenerateDueView(APIView):
    @extend_schema(operation_id="maintenance_generate_due", request=_Co, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        b = _Co(data=request.data)
        b.is_valid(raise_exception=True)
        c = company_of(request, b.validated_data["company"], svc.SCHEDULES)
        made = svc.generate_due(actor=request.user, company=c)
        return Response({"created": len(made), "results": [wo_dict(WorkOrder.objects.unscoped().select_related("asset").get(pk=w.pk)) for w in made]})
