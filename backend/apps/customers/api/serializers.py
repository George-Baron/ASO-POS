from __future__ import annotations

from rest_framework import serializers

from apps.core.api.serializers import ScopedPKField
from apps.core.models import Company
from apps.customers.models import Customer, LoyaltyEntry


class CustomerSerializer(serializers.ModelSerializer):
    company = ScopedPKField(queryset=Company.objects)
    loyalty_balance = serializers.IntegerField(source="loyalty_account.balance", read_only=True)

    class Meta:
        model = Customer
        fields = ["id", "company", "name", "phone", "phone_normalised", "email", "is_active", "loyalty_balance",
                  "created_at"]
        read_only_fields = ["id", "phone_normalised", "created_at"]
        validators: list = []


class LoyaltyEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LoyaltyEntry
        fields = ["id", "kind", "points", "balance_after", "source_type", "source_id", "memo", "reverses", "created_by",
                  "created_at"]
        read_only_fields = fields


class AdjustSerializer(serializers.Serializer):
    points = serializers.IntegerField()
    memo = serializers.CharField(max_length=255)
    key = serializers.CharField(max_length=64)  # chosen by the caller so a retry cannot double-post


class LoyaltyRuleSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    earn_points = serializers.IntegerField(min_value=0)
    per_amount = serializers.DecimalField(max_digits=20, decimal_places=4, coerce_to_string=True)
