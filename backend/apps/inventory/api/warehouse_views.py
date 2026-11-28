"""Stock transfers and cycle counts."""

from __future__ import annotations

from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.inventory.models import CycleCount, CycleCountLine, StockTransfer, StockTransferLine
from apps.inventory.services import warehouse as svc


class TransferLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    from_code = serializers.CharField(source="from_location.code", read_only=True)
    to_code = serializers.CharField(source="to_location.code", read_only=True)

    class Meta:
        model = StockTransferLine
        fields = ["line_no", "variant", "sku", "batch", "from_location", "from_code", "to_location", "to_code", "quantity"]
        read_only_fields = fields


class TransferSerializer(serializers.ModelSerializer):
    lines = TransferLineSerializer(many=True, read_only=True)
    move_reference = serializers.CharField(source="move.reference", read_only=True)

    class Meta:
        model = StockTransfer
        fields = ["id", "company", "branch", "reference", "status", "reason_code", "memo", "reversed_reason", "move_reference", "created_by", "created_at", "lines"]
        read_only_fields = fields


class TransferLineInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    from_location = serializers.IntegerField()
    to_location = serializers.IntegerField()
    batch = serializers.IntegerField(required=False, allow_null=True, default=None)
    quantity = serializers.CharField(max_length=24)


class TransferCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    reason_code = serializers.CharField(max_length=12)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = TransferLineInSerializer(many=True)


class WarehouseReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


def _scope(request, company_id, branch_id):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first()
    if company is None or branch is None:
        raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
    return company, branch


class TransferViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Move stock between locations of one branch. Posts at once; undone only by a reversal."""

    model, serializer_class = StockTransfer, TransferSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "inventory.transfer.view", "retrieve": "inventory.transfer.view", "create": "inventory.transfer.create",
                      "reverse": "inventory.transfer.create"}

    def get_queryset(self):
        u = self.request.user
        lines = StockTransferLine.objects.for_user(u).select_related("variant", "from_location", "to_location").order_by("line_no")
        return StockTransfer.objects.for_user(u).select_related("move").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")

    def _out(self, t, code=status.HTTP_200_OK):
        return Response(TransferSerializer(self.get_queryset().get(pk=t.pk)).data, status=code)

    @extend_schema(request=TransferCreateSerializer, responses={201: TransferSerializer, 200: TransferSerializer})
    def create(self, request, *args, **kwargs):
        body = TransferCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        t, created = svc.create_transfer(actor=request.user, company=company, branch=branch, client_key=d["client_key"], reason_code=d["reason_code"], memo=d["memo"],
                                         lines=[svc.TransferLineIn(x["variant"], x["from_location"], x["to_location"], x["quantity"], x["batch"]) for x in d["lines"]])
        return self._out(t, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=WarehouseReasonSerializer, responses={200: TransferSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = WarehouseReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._out(svc.reverse_transfer(actor=request.user, transfer=self.get_object(), reason=body.validated_data["reason"]))


class CountLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    name = serializers.CharField(source="variant.product.name", read_only=True)

    class Meta:
        model = CycleCountLine
        fields = ["line_no", "variant", "sku", "name", "batch", "expected", "counted"]
        read_only_fields = fields


class CountSerializer(serializers.ModelSerializer):
    """While a blind count is open the expected quantities and differences are not sent at all."""

    location_code = serializers.CharField(source="location.code", read_only=True)
    adjustment_reference = serializers.SerializerMethodField()
    adjustment_status = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    class Meta:
        model = CycleCount
        fields = ["id", "company", "branch", "location", "location_code", "reference", "status", "blind", "memo", "closing_note", "adjustment",
                  "adjustment_reference", "adjustment_status", "created_at", "closed_at", "lines"]
        read_only_fields = fields

    def get_adjustment_reference(self, obj) -> str:
        return obj.adjustment.reference if obj.adjustment_id else ""

    def get_adjustment_status(self, obj) -> str:
        return obj.adjustment.status if obj.adjustment_id else ""

    def get_lines(self, obj) -> list[dict]:
        hide = obj.blind and obj.status == "open"
        out = []
        for ln in obj.lines.all():
            row = CountLineSerializer(ln).data
            if hide:
                row.pop("expected")
            else:
                row["variance"] = None if ln.counted is None else str(ln.counted - ln.expected)
            out.append(row)
        return out


class CountEntrySerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    batch = serializers.IntegerField(required=False, allow_null=True, default=None)
    counted = serializers.CharField(max_length=24)


class CountOpenSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    location = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    blind = serializers.BooleanField(required=False, default=True)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class CountEntriesSerializer(serializers.Serializer):
    entries = CountEntrySerializer(many=True)


class CountNoteSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class CycleCountViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Open a count of one location, enter what was counted, finish it. Differences go for approval as a stock adjustment."""

    model, serializer_class = CycleCount, CountSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "inventory.count.view", "retrieve": "inventory.count.view", "create": "inventory.count.manage", "enter": "inventory.count.manage",
                      "refresh": "inventory.count.manage", "finish": "inventory.count.manage", "cancel": "inventory.count.manage"}

    def get_queryset(self):
        u = self.request.user
        lines = CycleCountLine.objects.for_user(u).select_related("variant__product").order_by("line_no")
        qs = CycleCount.objects.for_user(u).select_related("location", "adjustment").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, c, code=status.HTTP_200_OK):
        return Response(CountSerializer(self.get_queryset().get(pk=c.pk)).data, status=code)

    @extend_schema(request=CountOpenSerializer, responses={201: CountSerializer, 200: CountSerializer})
    def create(self, request, *args, **kwargs):
        body = CountOpenSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        loc = StockLocation.objects.for_user(request.user).filter(pk=d["location"], branch=branch).first()
        if loc is None:
            raise ValidationFailure("Unknown location.", code="unknown_location")
        c, created = svc.open_count(actor=request.user, company=company, branch=branch, location=loc, client_key=d["client_key"], blind=d["blind"], memo=d["memo"])
        return self._out(c, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=CountEntriesSerializer, responses={200: CountSerializer})
    @action(detail=True, methods=["post"], url_path="counts")
    def enter(self, request, pk=None):
        body = CountEntriesSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        c = self.get_object()
        svc.enter_counts(actor=request.user, count=c, entries=[svc.CountIn(x["variant"], x["counted"], x["batch"]) for x in body.validated_data["entries"]])
        return self._out(c)

    @extend_schema(request=None, responses={200: CountSerializer})
    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        c = self.get_object()
        svc.refresh_moved(actor=request.user, count=c)
        return self._out(c)

    @extend_schema(request=CountNoteSerializer, responses={200: CountSerializer})
    @action(detail=True, methods=["post"])
    def finish(self, request, pk=None):
        body = CountNoteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        c = self.get_object()
        svc.finish_count(actor=request.user, count=c, note=body.validated_data["note"])
        return self._out(c)

    @extend_schema(request=WarehouseReasonSerializer, responses={200: CountSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = WarehouseReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        c = self.get_object()
        svc.cancel_count(actor=request.user, count=c, reason=body.validated_data["reason"])
        return self._out(c)


# ---- stock sent between branches ------------------------------------------------------------------------------------
from django.db.models import Q  # noqa: E402

from apps.core.models.scoping import compute_scope  # noqa: E402
from apps.inventory.models import BranchTransfer, BranchTransferLine  # noqa: E402


class BranchTransferLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    from_code = serializers.CharField(source="from_location.code", read_only=True)

    class Meta:
        model = BranchTransferLine
        fields = ["line_no", "variant", "sku", "batch", "from_location", "from_code", "quantity", "received"]
        read_only_fields = fields


class BranchTransferSerializer(serializers.ModelSerializer):
    from_branch_name = serializers.CharField(source="from_branch.name", read_only=True)
    to_branch_name = serializers.CharField(source="to_branch.name", read_only=True)
    transit_code = serializers.CharField(source="transit_location.code", read_only=True)
    lines = BranchTransferLineSerializer(many=True, read_only=True)

    class Meta:
        model = BranchTransfer
        fields = ["id", "company", "from_branch", "from_branch_name", "to_branch", "to_branch_name", "transit_location", "transit_code", "reference", "status", "memo",
                  "closing_note", "shipped_at", "received_at", "lines"]
        read_only_fields = fields


class ShipLineInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    from_location = serializers.IntegerField()
    batch = serializers.IntegerField(required=False, allow_null=True, default=None)
    quantity = serializers.CharField(max_length=24)


class ShipSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    from_branch = serializers.IntegerField()
    to_branch = serializers.IntegerField()
    transit_location = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = ShipLineInSerializer(many=True)


class ReceiveEntrySerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)
    location = serializers.IntegerField()


class ReceiveSerializer(serializers.Serializer):
    client_key = serializers.CharField(max_length=64)
    entries = ReceiveEntrySerializer(many=True)


class BranchTransferViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Stock sent between branches. People at either end can see it; the sender ships, the receiver receives."""

    model, serializer_class = BranchTransfer, BranchTransferSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "inventory.branchtransfer.view", "retrieve": "inventory.branchtransfer.view", "create": "inventory.branchtransfer.ship",
                      "receive": "inventory.branchtransfer.receive", "close_short": "inventory.branchtransfer.receive"}

    def get_queryset(self):
        u = self.request.user
        sent = BranchTransfer.objects.for_user(u).values("pk")
        sc = compute_scope(u)
        inbound = Q(to_branch_id__in=sc.branches) | Q(company_id__in=sc.full_companies)
        qs = BranchTransfer.objects.unscoped().filter(Q(pk__in=sent) | inbound)
        lines = BranchTransferLine.objects.unscoped().select_related("variant", "from_location").order_by("line_no")
        return qs.select_related("from_branch", "to_branch", "transit_location").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-shipped_at", "-pk")

    def check_object_permissions(self, request, obj):
        if self.action in ("receive", "close_short"):
            return  # the receiving branch is not the object's scope branch; the service checks the permission at the receiving branch
        super().check_object_permissions(request, obj)

    def _out(self, t, code=status.HTTP_200_OK):
        return Response(BranchTransferSerializer(self.get_queryset().get(pk=t.pk)).data, status=code)

    @extend_schema(request=ShipSerializer, responses={201: BranchTransferSerializer, 200: BranchTransferSerializer})
    def create(self, request, *args, **kwargs):
        body = ShipSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, src = _scope(request, d["company"], d["from_branch"])
        dest = Branch.objects.unscoped().filter(pk=d["to_branch"], company=company).first()
        transit = StockLocation.objects.unscoped().filter(pk=d["transit_location"], company=company).first()
        if dest is None or transit is None:
            raise ValidationFailure("Unknown receiving branch or location.", code="unknown_scope")
        t, created = svc.ship_transfer(actor=request.user, company=company, from_branch=src, to_branch=dest, transit_location=transit, client_key=d["client_key"],
                                       memo=d["memo"], lines=[svc.ShipLineIn(x["variant"], x["from_location"], x["quantity"], x["batch"]) for x in d["lines"]])
        return self._out(t, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=ReceiveSerializer, responses={200: BranchTransferSerializer})
    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        body = ReceiveSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        t = self.get_object()
        svc.receive_transfer(actor=request.user, transfer=t, client_key=body.validated_data["client_key"],
                             entries=[svc.ReceiveIn(x["line_no"], x["quantity"], x["location"]) for x in body.validated_data["entries"]])
        return self._out(t)

    @extend_schema(request=WarehouseReasonSerializer, responses={200: BranchTransferSerializer})
    @action(detail=True, methods=["post"], url_path="close-short")
    def close_short(self, request, pk=None):
        body = WarehouseReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        t = self.get_object()
        svc.close_short(actor=request.user, transfer=t, reason=body.validated_data["reason"])
        return self._out(t)
