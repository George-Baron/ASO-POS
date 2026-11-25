from __future__ import annotations

from rest_framework import serializers

from apps.inventory.models import StockAdjustment, StockAdjustmentLine, StockMove, StockMoveLine, StockQuant


class StockQuantSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    product_name = serializers.CharField(source="variant.product.name", read_only=True)
    location_code = serializers.CharField(source="location.code", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True, default=None)

    class Meta:
        model = StockQuant
        fields = ["id", "company", "branch", "location", "location_code", "variant", "sku", "product_name", "batch",
                  "batch_number", "quantity", "updated_at"]
        read_only_fields = fields


class StockMoveLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)

    class Meta:
        model = StockMoveLine
        fields = ["line_no", "variant", "sku", "batch", "from_location", "to_location", "quantity", "unit_cost",
                  "cost_amount", "cost_estimated"]
        read_only_fields = fields


class StockMoveSerializer(serializers.ModelSerializer):
    lines = serializers.SerializerMethodField()

    def get_lines(self, obj) -> list[dict]:
        cache = getattr(obj, "_prefetched_objects_cache", {})
        rows = cache["lines"] if "lines" in cache else obj.lines.unscoped().select_related("variant")
        return StockMoveLineSerializer(rows, many=True).data

    class Meta:
        model = StockMove
        fields = ["id", "company", "branch", "reference", "move_type", "source_type", "source_id", "reverses", "memo",
                  "posted_at", "created_by", "lines"]
        read_only_fields = fields


class ValuationSerializer(serializers.Serializer):
    branch = serializers.IntegerField()
    variant = serializers.IntegerField(allow_null=True)
    value = serializers.DecimalField(max_digits=24, decimal_places=4)


class AdjustmentLineSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    location_code = serializers.CharField(source="location.code", read_only=True)

    class Meta:
        model = StockAdjustmentLine
        fields = ["line_no", "variant", "sku", "location", "location_code", "batch", "quantity_delta", "unit_cost"]
        read_only_fields = fields


class AdjustmentSerializer(serializers.ModelSerializer):
    lines = AdjustmentLineSerializer(many=True, read_only=True)

    class Meta:
        model = StockAdjustment
        fields = ["id", "company", "branch", "reference", "status", "reason_code", "memo", "estimated_value",
                  "created_by", "created_at", "lines"]
        read_only_fields = fields


class AdjustmentLineInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    location = serializers.IntegerField()
    batch = serializers.IntegerField(required=False, allow_null=True, default=None)
    quantity_delta = serializers.DecimalField(max_digits=20, decimal_places=4)
    unit_cost = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, allow_null=True, default=None)


class AdjustmentCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    reason_code = serializers.CharField(max_length=20)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = AdjustmentLineInSerializer(many=True)


class AdjustmentPostSerializer(serializers.Serializer):
    entry_date = serializers.DateField(required=False)


class AdjustmentCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class InventoryAccountsSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    inventory = serializers.IntegerField()
    adjustment = serializers.IntegerField()
