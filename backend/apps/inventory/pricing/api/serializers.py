from __future__ import annotations

from rest_framework import serializers

from apps.core.api.serializers import ScopedPKField
from apps.core.models import Company
from apps.inventory.pricing.models import METHODS, PriceHistory, PriceLevel, PriceList, PriceListItem


class PriceLevelSerializer(serializers.ModelSerializer):
    company = ScopedPKField(queryset=Company.objects)

    class Meta:
        model = PriceLevel
        fields = ["id", "company", "code", "name", "sort_order", "is_active"]
        read_only_fields = ["id", "is_active"]
        validators: list = []


class ItemSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)

    class Meta:
        model = PriceListItem
        fields = ["variant", "sku", "packaging_id", "min_quantity", "method", "value"]
        read_only_fields = fields


class ItemInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    method = serializers.ChoiceField(choices=METHODS)
    value = serializers.DecimalField(max_digits=20, decimal_places=4)
    min_quantity = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, default=1)
    packaging_id = serializers.IntegerField(required=False, allow_null=True, default=None)


class PriceListSerializer(serializers.ModelSerializer):
    items = ItemSerializer(many=True, read_only=True)
    level_code = serializers.CharField(source="level.code", read_only=True)

    class Meta:
        model = PriceList
        fields = ["id", "company", "branch", "name", "level", "level_code", "currency", "priority", "start_date", "end_date",
                  "status", "is_active", "supersedes", "default_method", "default_value", "created_by", "created_at", "items"]
        read_only_fields = fields


class PriceListCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField(required=False, allow_null=True, default=None)
    level = serializers.IntegerField()
    name = serializers.CharField(max_length=120)
    priority = serializers.IntegerField(required=False, default=0)
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True, default=None)
    default_method = serializers.ChoiceField(choices=METHODS[1:], required=False, allow_blank=True, default="")
    default_value = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, allow_null=True, default=None)
    items = ItemInSerializer(many=True, required=False, default=list)


class ItemsReplaceSerializer(serializers.Serializer):
    items = ItemInSerializer(many=True)


class PricingReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class SettingsSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    costing_method = serializers.CharField(required=False)
    rounding_step = serializers.DecimalField(max_digits=10, decimal_places=4, required=False)


class HistorySerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    price_list_name = serializers.CharField(source="price_list.name", read_only=True)

    class Meta:
        model = PriceHistory
        fields = ["id", "price_list", "price_list_name", "variant", "sku", "packaging_id", "min_quantity", "method", "value", "price", "cost",
                  "below_cost", "actor", "recorded_at"]
        read_only_fields = fields
