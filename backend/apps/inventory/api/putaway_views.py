"""Putaway rules and suggestions."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.inventory.models import PutawayRule
from apps.inventory.services import putaway as svc


class PutawayRuleSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    location_code = serializers.CharField(source="location.code", read_only=True)

    class Meta:
        model = PutawayRule
        fields = ["id", "company", "branch", "variant", "sku", "location", "location_code", "priority", "max_quantity"]
        read_only_fields = fields


class PutawayRuleCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    variant = serializers.IntegerField()
    location = serializers.IntegerField()
    priority = serializers.IntegerField(required=False, default=10, min_value=0)
    max_quantity = serializers.CharField(max_length=24, required=False, allow_null=True, allow_blank=True, default=None)


class PutawayRuleUpdateSerializer(serializers.Serializer):
    priority = serializers.IntegerField(required=False, min_value=0)
    max_quantity = serializers.CharField(max_length=24, required=False, allow_null=True, allow_blank=True)


def _scope(request, company_id, branch_id):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first()
    if company is None or branch is None:
        raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
    return company, branch


class PutawayRuleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin, ScopedViewSet):
    model, serializer_class = PutawayRule, PutawayRuleSerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    permission_map = {"list": "inventory.putaway.view", "retrieve": "inventory.putaway.view", "create": "inventory.putaway.manage",
                      "partial_update": "inventory.putaway.manage", "destroy": "inventory.putaway.manage"}

    def get_queryset(self):
        qs = PutawayRule.objects.for_user(self.request.user).select_related("variant", "location")
        p = self.request.query_params
        if p.get("branch"):
            qs = qs.filter(branch_id=p["branch"])
        if p.get("variant"):
            qs = qs.filter(variant_id=p["variant"])
        return qs

    @extend_schema(request=PutawayRuleCreateSerializer, responses={201: PutawayRuleSerializer})
    def create(self, request, *args, **kwargs):
        body = PutawayRuleCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        r = svc.create_rule(actor=request.user, company=company, branch=branch, variant_id=d["variant"], location_id=d["location"], priority=d["priority"], max_quantity=d["max_quantity"])
        return Response(PutawayRuleSerializer(self.get_queryset().get(pk=r.pk)).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=PutawayRuleUpdateSerializer, responses={200: PutawayRuleSerializer})
    def partial_update(self, request, *args, **kwargs):
        body = PutawayRuleUpdateSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        rule = self.get_object()
        kw = {k: v for k, v in body.validated_data.items()}
        svc.update_rule(actor=request.user, rule=rule, **kw)
        return Response(PutawayRuleSerializer(self.get_queryset().get(pk=rule.pk)).data)

    def perform_destroy(self, instance):
        svc.delete_rule(actor=self.request.user, rule=instance)


class PutawaySuggestView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("branch", OpenApiTypes.INT, required=True),
                               OpenApiParameter("variant", OpenApiTypes.INT, required=True), OpenApiParameter("quantity", OpenApiTypes.STR, required=True)],
                   responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        try:
            company_id, branch_id, variant_id = (int(request.query_params[k]) for k in ("company", "branch", "variant"))
        except (KeyError, ValueError):
            raise ValidationFailure("company, branch and variant are required numbers.", code="bad_parameter") from None
        company, branch = _scope(request, company_id, branch_id)
        r = svc.suggest(actor=request.user, company=company, branch=branch, variant_id=variant_id, quantity=request.query_params.get("quantity", ""))
        return Response({"variant": r["variant"], "quantity": str(r["quantity"]), "unplaced": str(r["unplaced"]), "has_rules": r["has_rules"],
                         "placements": [{"location": p.location_id, "code": p.code, "quantity": str(p.quantity), "room_before": None if p.room_before is None else str(p.room_before)}
                                        for p in r["placements"]]})
