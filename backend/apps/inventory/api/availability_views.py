"""Availability, holds, recalls, reservations, allocation, replenishment and the product finder (doc 31).

Every view is thin: it checks the company and branch are the caller's, then calls a service, which checks the permission."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import rbac
from apps.inventory.models import Recall
from apps.inventory.services import allocation, availability, finder, holds, recall, replenishment


def _scope(request, company_id, branch_id=None):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    if company is None:
        raise ValidationFailure("Unknown company.", code="unknown_scope")
    if branch_id is None:
        return company, None
    branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first()
    if branch is None:
        raise ValidationFailure("Unknown branch.", code="unknown_scope")
    return company, branch


def _ids(request, *names):
    try:
        return [int(request.query_params[n]) for n in names]
    except (KeyError, ValueError):
        raise ValidationFailure(f"{', '.join(names)} are required numbers.", code="bad_parameter") from None


class ScopeIn(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()


class ReserveLineIn(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)
    batch = serializers.IntegerField(required=False, allow_null=True, default=None)


class ReserveIn(ScopeIn):
    source_type = serializers.CharField(max_length=40)
    source_id = serializers.CharField(max_length=64)
    lines = ReserveLineIn(many=True)


class ReleaseIn(ScopeIn):
    source_type = serializers.CharField(max_length=40)
    source_id = serializers.CharField(max_length=64)
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class HoldIn(ScopeIn):
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)
    reason_code = serializers.CharField(max_length=12)
    batch = serializers.IntegerField(required=False, allow_null=True, default=None)
    location = serializers.IntegerField(required=False, allow_null=True, default=None)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class HoldReleaseIn(serializers.Serializer):
    company = serializers.IntegerField()
    hold_ref = serializers.CharField(max_length=40)
    reason = serializers.CharField(max_length=500)
    quantity = serializers.CharField(max_length=24, required=False, allow_null=True, allow_blank=True, default=None)
    second_person = serializers.IntegerField(required=False, allow_null=True, default=None)


class AllocateIn(ScopeIn):
    source_type = serializers.CharField(max_length=40)
    source_id = serializers.CharField(max_length=64)
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)
    allow_short = serializers.BooleanField(required=False, default=False)


class RecallIn(serializers.Serializer):
    company = serializers.IntegerField()
    batches = serializers.ListField(child=serializers.IntegerField(), min_length=1, max_length=200)
    reason = serializers.CharField(max_length=500)


class RecallCloseIn(serializers.Serializer):
    note = serializers.CharField(max_length=500)


class HoldLimitIn(serializers.Serializer):
    company = serializers.IntegerField()
    limit = serializers.CharField(max_length=24, allow_null=True, allow_blank=True)


class FinderView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("branch", OpenApiTypes.INT, required=True),
                               OpenApiParameter("q", OpenApiTypes.STR, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c, b = _ids(request, "company", "branch")
        company, branch = _scope(request, c, b)
        return Response({"results": finder.find(actor=request.user, branch=branch, query=request.query_params.get("q", ""))})


class AvailabilityView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("branch", OpenApiTypes.INT, required=True),
                               OpenApiParameter("variant", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c, b, v = _ids(request, "company", "branch", "variant")
        company, branch = _scope(request, c, b)
        rbac.require_perm(request.user, "inventory.stock.view", company.pk, branch.pk)
        return Response(availability.position(branch.pk, v).as_dict())


class ReserveView(APIView):
    @extend_schema(request=ReserveIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        body = ReserveIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        ev = availability.reserve(actor=request.user, company=company, branch=branch, source_type=d["source_type"], source_id=d["source_id"],
                                  lines=[availability.ReserveIn(x["variant"], x["quantity"], x["batch"]) for x in d["lines"]])
        return Response({"reserved": [{"variant": e.variant_id, "batch": e.batch_id, "quantity": f"{e.quantity:f}"} for e in ev],
                         "open": availability.open_reservations(branch.pk, d["source_type"], d["source_id"])}, status=status.HTTP_201_CREATED)


class ReleaseReservationView(APIView):
    @extend_schema(request=ReleaseIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        body = ReleaseIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        n = availability.release(actor=request.user, company=company, branch=branch, source_type=d["source_type"], source_id=d["source_id"], reason=d["reason"])
        return Response({"released_lines": n})


class AllocateView(APIView):
    @extend_schema(request=AllocateIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        body = AllocateIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        rows, short = allocation.allocate(actor=request.user, company=company, branch=branch, source_type=d["source_type"], source_id=d["source_id"],
                                          variant_id=d["variant"], quantity=d["quantity"], allow_short=d["allow_short"])
        return Response({"picks": [{"location": r.location_id, "batch": r.batch_id, "quantity": f"{r.quantity:f}", "method": r.method} for r in rows], "short": f"{short:f}"},
                        status=status.HTTP_201_CREATED)


class HoldsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("branch", OpenApiTypes.INT, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        company, branch = _scope(request, _ids(request, "company")[0], request.query_params.get("branch") or None)
        rbac.require_perm(request.user, "inventory.stock.view", company.pk, branch.pk if branch else None)
        return Response({"results": holds.open_holds(company.pk, branch.pk if branch else None), "release_limit": None if holds.hold_limit(company.pk) is None else f"{holds.hold_limit(company.pk):.4f}"})

    @extend_schema(request=HoldIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        body = HoldIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        ev = holds.place_hold(actor=request.user, company=company, branch=branch, variant_id=d["variant"], quantity=d["quantity"], reason_code=d["reason_code"],
                              batch_id=d["batch"], location_id=d["location"], note=d["note"])
        return Response({"hold_ref": ev.hold_ref, "quantity": f"{ev.quantity:f}"}, status=status.HTTP_201_CREATED)


class HoldReleaseView(APIView):
    @extend_schema(request=HoldReleaseIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        body = HoldReleaseIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        second = None
        if d["second_person"]:
            from django.contrib.auth import get_user_model
            second = get_user_model().objects.filter(pk=d["second_person"], is_active=True).first()
        ev = holds.release_hold(actor=request.user, company=company, hold_ref=d["hold_ref"], reason=d["reason"], quantity=d["quantity"], second_person=second)
        return Response({"released": f"{ev.quantity:f}", "value": f"{ev.value:f}", "approved_by": ev.approved_by_id})


class HoldLimitView(APIView):
    @extend_schema(request=HoldLimitIn, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = HoldLimitIn(data=request.data)
        body.is_valid(raise_exception=True)
        company, _ = _scope(request, body.validated_data["company"])
        row = holds.set_hold_limit(actor=request.user, company=company, limit=body.validated_data["limit"])
        return Response({"release_limit": None if row.hold_release_limit is None else f"{row.hold_release_limit:.4f}"})


class RecallsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        company, _ = _scope(request, _ids(request, "company")[0])
        rbac.require_perm(request.user, recall.MANAGE, company.pk)
        rows = Recall.objects.unscoped().filter(company=company).order_by("-id")[:100]
        return Response({"results": [{"id": r.pk, "reference": r.reference, "reason": r.reason, "status": r.status, "created_at": r.created_at.isoformat()} for r in rows]})

    @extend_schema(request=RecallIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        body = RecallIn(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        rc, placed = recall.start_recall(actor=request.user, company=company, batch_ids=d["batches"], reason=d["reason"])
        return Response({"id": rc.pk, "reference": rc.reference, "holds": [{"hold_ref": h.hold_ref, "branch": h.branch_id, "quantity": f"{h.quantity:f}"} for h in placed]}, status=status.HTTP_201_CREATED)


class RecallTraceView(APIView):
    """The stock moves of the recalled batches. (Sales and customers are added by /sales/recalls/<id>/trace/.)"""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk: int):
        rc = Recall.objects.for_user(request.user).filter(pk=pk).first()
        if rc is None:
            raise ValidationFailure("Unknown recall.", code="not_found")
        return Response({"reference": rc.reference, "status": rc.status, "moves": recall.trace(actor=request.user, recall=rc)})


class RecallCloseView(APIView):
    @extend_schema(request=RecallCloseIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        body = RecallCloseIn(data=request.data)
        body.is_valid(raise_exception=True)
        rc = Recall.objects.for_user(request.user).filter(pk=pk).first()
        if rc is None:
            raise ValidationFailure("Unknown recall.", code="not_found")
        r = recall.close_recall(actor=request.user, recall=rc, note=body.validated_data["note"])
        return Response({"status": r.status})


class ReplenishmentView(APIView):
    """Suggestions from reorder level, lead time and sales rate, before counting what is already on order (purchasing adds that)."""

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("branch", OpenApiTypes.INT, required=True),
                               OpenApiParameter("days", OpenApiTypes.INT, required=False)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c, b = _ids(request, "company", "branch")
        company, branch = _scope(request, c, b)
        try:
            days = int(request.query_params.get("days", 30))
        except ValueError:
            raise ValidationFailure("days must be a number.", code="bad_parameter") from None
        return Response({"results": replenishment.suggest(actor=request.user, branch=branch, days=days)})
