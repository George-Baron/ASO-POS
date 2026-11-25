from __future__ import annotations

from rest_framework import serializers

from apps.accounting.models import Account, FiscalPeriod, JournalEntry, JournalLine
from apps.core.api.serializers import ScopedPKField
from apps.core.models import Company


class AccountSerializer(serializers.ModelSerializer):
    company = ScopedPKField(queryset=Company.objects)
    parent = ScopedPKField(queryset=Account.objects, required=False, allow_null=True)

    class Meta:
        model = Account
        fields = ["id", "company", "parent", "code", "name", "type", "is_postable", "is_active", "created_at"]
        read_only_fields = ["id", "created_at", "is_postable"]
        validators: list = []


class FiscalPeriodSerializer(serializers.ModelSerializer):
    company = ScopedPKField(queryset=Company.objects)

    class Meta:
        model = FiscalPeriod
        fields = ["id", "company", "name", "start_date", "end_date", "status"]
        read_only_fields = ["id", "status"]
        validators: list = []


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class ReverseSerializer(ReasonSerializer):
    entry_date = serializers.DateField(required=False)


class ImportSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    csv = serializers.CharField(max_length=2_000_000)


class FiscalYearSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    year = serializers.IntegerField(min_value=2000, max_value=2100)


class JournalLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)

    class Meta:
        model = JournalLine
        fields = ["line_no", "account", "account_code", "account_name", "debit", "credit", "description"]


class JournalEntrySerializer(serializers.ModelSerializer):
    lines = JournalLineSerializer(many=True, read_only=True)
    reversed_by = serializers.SerializerMethodField()

    class Meta:
        model = JournalEntry
        fields = ["id", "company", "branch", "reference", "entry_date", "period", "source_type", "source_id",
                  "posting_kind", "memo", "currency", "total_debit", "total_credit", "reverses", "reversed_by",
                  "created_by", "created_at", "lines"]

    def get_reversed_by(self, obj) -> int | None:
        rev = getattr(obj, "reversal", None)
        return rev.pk if rev else None
