"""Pick, pack and dispatch."""

from __future__ import annotations

from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.sales.models import PickList, PickListLine, SalesOrder, WebOrder
from apps.sales.services import pick as svc


class PickLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = PickListLine
        fields = ["line_no", "variant", "sku", "name", "quantity", "picked", "short_reason"]
        read_only_fields = fields


class PickListSerializer(serializers.ModelSerializer):
    order_reference = serializers.SerializerMethodField()
    order_kind = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    delivery_address = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = PickList
        fields = ["id", "company", "branch", "reference", "status", "order", "web_order", "order_reference", "order_kind", "customer_name", "delivery_address",
                  "packages", "pack_note", "carrier", "waybill", "dispatched_at", "delivered_at", "delivered_to", "delivery_note", "closing_note", "created_at", "lines"]
        read_only_fields = fields

    def get_order_reference(self, obj) -> str:
        return (obj.order or obj.web_order).reference

    def get_order_kind(self, obj) -> str:
        return "customer_order" if obj.order_id else "online_order"

    def get_customer_name(self, obj) -> str:
        return (obj.order or obj.web_order).customer_name

    def get_delivery_address(self, obj) -> str:
        return obj.web_order.delivery_address if obj.web_order_id else ""

    def get_lines(self, obj) -> list[dict]:
        lines = list(obj.lines.all())
        where = svc.bins_for(obj.branch_id, [x.variant_id for x in lines]) if obj.status in ("open", "picked") else {}
        return [{**PickLineSerializer(x).data, "bins": where.get(x.variant_id, [])} for x in lines]


class PickCreateSerializer(serializers.Serializer):
    client_key = serializers.CharField(max_length=64)
    order = serializers.IntegerField(required=False, allow_null=True, default=None)
    web_order = serializers.IntegerField(required=False, allow_null=True, default=None)


class PickEntrySerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    picked = serializers.CharField(max_length=24)
    short_reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class PickEntriesSerializer(serializers.Serializer):
    entries = PickEntrySerializer(many=True)


class PackSerializer(serializers.Serializer):
    packages = serializers.CharField(max_length=6)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class DispatchSerializer(serializers.Serializer):
    carrier = serializers.CharField(max_length=100)
    waybill = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class PickReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class DeliverSerializer(serializers.Serializer):
    received_by = serializers.CharField(max_length=200)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    delivered_at = serializers.DateTimeField(required=False, allow_null=True, default=None)  # when the driver tapped it, if the phone was offline


class PickListViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = PickList, PickListSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.pick.view", "retrieve": "sales.pick.view", "create": "sales.pick.manage", "picks": "sales.pick.manage", "picked": "sales.pick.manage",
                      "pack": "sales.pick.manage", "deliver": "sales.pick.deliver", "send_out": "sales.pick.manage", "cancel": "sales.pick.manage"}

    def get_queryset(self):
        u = self.request.user
        lines = PickListLine.objects.for_user(u).order_by("line_no")
        qs = PickList.objects.for_user(u).select_related("order", "web_order").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, p, code=status.HTTP_200_OK):
        return Response(PickListSerializer(self.get_queryset().get(pk=p.pk)).data, status=code)

    @extend_schema(request=PickCreateSerializer, responses={201: PickListSerializer, 200: PickListSerializer})
    def create(self, request, *args, **kwargs):
        body = PickCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        order = SalesOrder.objects.for_user(request.user).filter(pk=d["order"]).first() if d["order"] else None
        web = WebOrder.objects.for_user(request.user).filter(pk=d["web_order"]).first() if d["web_order"] else None
        if (d["order"] and order is None) or (d["web_order"] and web is None):
            raise ValidationFailure("Unknown order.", code="unknown_order")
        p, created = svc.create_pick_list(actor=request.user, client_key=d["client_key"], order=order, web_order=web)
        return self._out(p, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=PickEntriesSerializer, responses={200: PickListSerializer})
    @action(detail=True, methods=["post"], url_path="picks")
    def picks(self, request, pk=None):
        body = PickEntriesSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = self.get_object()
        svc.record_picks(actor=request.user, pick_list=p, entries=[svc.PickIn(x["line_no"], x["picked"], x["short_reason"]) for x in body.validated_data["entries"]])
        return self._out(p)

    @extend_schema(request=None, responses={200: PickListSerializer})
    @action(detail=True, methods=["post"])
    def picked(self, request, pk=None):
        p = self.get_object()
        svc.confirm_picked(actor=request.user, pick_list=p)
        return self._out(p)

    @extend_schema(request=PackSerializer, responses={200: PickListSerializer})
    @action(detail=True, methods=["post"])
    def pack(self, request, pk=None):
        body = PackSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = self.get_object()
        svc.pack(actor=request.user, pick_list=p, packages=body.validated_data["packages"], note=body.validated_data["note"])
        return self._out(p)

    @extend_schema(request=DispatchSerializer, responses={200: PickListSerializer})
    @action(detail=True, methods=["post"], url_path="dispatch")
    def send_out(self, request, pk=None):  # not "dispatch": that name belongs to the view machinery
        body = DispatchSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = self.get_object()
        svc.dispatch(actor=request.user, pick_list=p, carrier=body.validated_data["carrier"], waybill=body.validated_data["waybill"])
        return self._out(p)

    @extend_schema(request=DeliverSerializer, responses={200: PickListSerializer})
    @action(detail=True, methods=["post"])
    def deliver(self, request, pk=None):
        body = DeliverSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = self.get_object()
        svc.deliver(actor=request.user, pick_list=p, received_by=body.validated_data["received_by"], note=body.validated_data["note"],
                    delivered_at=body.validated_data["delivered_at"])
        return self._out(p)

    @extend_schema(request=PickReasonSerializer, responses={200: PickListSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = PickReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = self.get_object()
        svc.cancel(actor=request.user, pick_list=p, reason=body.validated_data["reason"])
        return self._out(p)
