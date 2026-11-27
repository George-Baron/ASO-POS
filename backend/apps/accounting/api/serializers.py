from __future__ import annotations

from rest_framework import serializers

from apps.accounting.models import (
    Account,
    BankStatement,
    BankStatementLine,
    FiscalPeriod,
    JournalEntry,
    JournalLine,
)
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


class BankStatementLineSerializer(serializers.ModelSerializer):
    matched_journal_line = serializers.SerializerMethodField()

    class Meta:
        model = BankStatementLine
        fields = ["id", "line_no", "txn_date", "description", "reference", "amount", "matched_journal_line"]
        read_only_fields = fields

    def get_matched_journal_line(self, obj) -> int | None:
        m = getattr(obj, "match", None)
        return m.journal_line_id if m else None


class BankStatementSerializer(serializers.ModelSerializer):
    lines = BankStatementLineSerializer(many=True, read_only=True)
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    lines_total = serializers.SerializerMethodField()
    lines_matched = serializers.SerializerMethodField()

    class Meta:
        model = BankStatement
        fields = ["id", "company", "account", "account_code", "account_name", "reference", "period_start", "period_end", "opening_balance",
                  "closing_balance", "status", "reconciled_at", "created_at", "lines_total", "lines_matched", "lines"]
        read_only_fields = fields

    def get_lines_total(self, obj) -> int:
        return len(obj.lines.all())

    def get_lines_matched(self, obj) -> int:
        return sum(1 for ln in obj.lines.all() if getattr(ln, "match", None))


class BankLineInSerializer(serializers.Serializer):
    txn_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=4)
    description = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class BankStatementCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    account = serializers.IntegerField()
    reference = serializers.CharField(max_length=100)
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    opening_balance = serializers.DecimalField(max_digits=20, decimal_places=4)
    closing_balance = serializers.DecimalField(max_digits=20, decimal_places=4)
    client_key = serializers.CharField(max_length=64)
    lines = BankLineInSerializer(many=True)


class BankMatchInSerializer(serializers.Serializer):
    line = serializers.IntegerField()
    journal_line = serializers.IntegerField()


class BankLineRefSerializer(serializers.Serializer):
    line = serializers.IntegerField()


class BankBookSerializer(serializers.Serializer):
    line = serializers.IntegerField()
    account = serializers.IntegerField()
    memo = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class BankAutoMatchSerializer(serializers.Serializer):
    days = serializers.IntegerField(min_value=0, max_value=90, required=False, default=7)


class YearEndCloseSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    retained_earnings = serializers.IntegerField()
