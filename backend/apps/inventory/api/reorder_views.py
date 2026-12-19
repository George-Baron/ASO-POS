from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status
from rest_framework.response import Response

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.inventory.models import ReorderLevel
from apps.inventory.services import reorder as svc


class ReorderLevelSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)

    class Meta:
        model = ReorderLevel
        fields = ["id", "company", "branch", "variant", "sku", "min_quantity", "reorder_quantity", "lead_time_days"]
        read_only_fields = fields


class ReorderLevelWriteSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    variant = serializers.IntegerField()
    min_quantity = serializers.CharField(max_length=24)
    reorder_quantity = serializers.CharField(max_length=24, required=False, allow_null=True, allow_blank=True, default=None)
    lead_time_days = serializers.IntegerField(required=False, allow_null=True, default=None, min_value=0, max_value=365)


class ReorderLevelViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin, ScopedViewSet):
    model, serializer_class = ReorderLevel, ReorderLevelSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]
    permission_map = {"list": "inventory.reorder.view", "retrieve": "inventory.reorder.view", "create": "inventory.reorder.manage", "destroy": "inventory.reorder.manage"}

    def get_queryset(self):
        qs = ReorderLevel.objects.for_user(self.request.user).select_related("variant")
        if b := self.request.query_params.get("branch"):
            qs = qs.filter(branch_id=b)
        return qs

    @extend_schema(request=ReorderLevelWriteSerializer, responses={201: ReorderLevelSerializer})
    def create(self, request, *args, **kwargs):
        body = ReorderLevelWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = Company.objects.for_user(request.user).filter(pk=d["company"]).first()
        branch = Branch.objects.for_user(request.user).filter(pk=d["branch"], company_id=d["company"]).first()
        if company is None or branch is None:
            raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
        row = svc.set_level(actor=request.user, company=company, branch=branch, variant_id=d["variant"], min_quantity=d["min_quantity"], reorder_quantity=d["reorder_quantity"], lead_time_days=d["lead_time_days"])
        return Response(ReorderLevelSerializer(self.get_queryset().get(pk=row.pk)).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        svc.remove_level(actor=self.request.user, level=instance)
