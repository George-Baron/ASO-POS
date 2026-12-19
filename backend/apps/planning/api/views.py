"""Planning endpoints: MRP runs."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import branch_of, company_of
from apps.core.exceptions import ValidationFailure
from apps.planning.models import MrpLine, MrpRun
from apps.planning.services import mrp

CO = OpenApiParameter("company", int, required=True)


class MrpRunIn(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)


def run_dict(r: MrpRun) -> dict:
    lines = MrpLine.objects.unscoped().filter(run=r).select_related("variant").order_by("variant_id")
    return {"id": r.pk, "reference": r.reference, "branch": r.branch_id, "requisition": r.requisition_id, "created_at": r.created_at.isoformat(),
            "lines": [{"variant": x.variant_id, "sku": x.variant.sku, "required": f"{x.required:f}", "available": f"{x.available:f}", "incoming": f"{x.incoming:f}",
                       "shortage": f"{x.shortage:f}"} for x in lines]}


class MrpRunsView(APIView):
    @extend_schema(operation_id="planning_mrp_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company", ""), mrp.RUN)
        return Response({"results": [run_dict(r) for r in MrpRun.objects.for_user(request.user).filter(company=c).order_by("-pk")[:50]]})

    @extend_schema(operation_id="planning_mrp_run", request=MrpRunIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = MrpRunIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = company_of(request, d["company"], mrp.RUN)
        br = branch_of(c, d["branch"])
        if br is None:
            raise ValidationFailure("Choose a branch.", code="bad_branch")
        r, created = mrp.run_mrp(actor=request.user, company=c, branch=br, client_key=d["client_key"])
        return Response(run_dict(r), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
