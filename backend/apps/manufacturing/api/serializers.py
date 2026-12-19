from rest_framework import serializers

from apps.manufacturing.models import (
    Bom,
    BomComponent,
    ProductionIssue,
    ProductionOrder,
    ProductionOrderComponent,
    QualityCheck,
)


class BomComponentSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)

    class Meta:
        model = BomComponent
        fields = ["id", "variant", "sku", "quantity", "scrap_percent"]
        read_only_fields = fields


class BomSerializer(serializers.ModelSerializer):
    components = BomComponentSerializer(many=True, read_only=True)
    output_sku = serializers.CharField(source="output_variant.sku", read_only=True)

    class Meta:
        model = Bom
        fields = ["id", "company", "code", "name", "output_variant", "output_sku", "output_quantity", "requires_quality_check", "is_active", "version", "components"]
        read_only_fields = fields


class ComponentInSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)
    scrap_percent = serializers.CharField(max_length=12, required=False, default="0")


class BomCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    code = serializers.CharField(max_length=30)
    name = serializers.CharField(max_length=200)
    output_variant = serializers.IntegerField()
    output_quantity = serializers.CharField(max_length=24)
    requires_quality_check = serializers.BooleanField(required=False, default=False)
    components = ComponentInSerializer(many=True)


class BomUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200, required=False)
    output_quantity = serializers.CharField(max_length=24, required=False)
    requires_quality_check = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(required=False)
    components = ComponentInSerializer(many=True, required=False)


class OrderComponentSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)

    class Meta:
        model = ProductionOrderComponent
        fields = ["id", "variant", "sku", "planned_quantity", "issued_quantity"]
        read_only_fields = fields


class IssueSerializer(serializers.ModelSerializer):
    reversed = serializers.SerializerMethodField()
    reversal_reason = serializers.SerializerMethodField()

    class Meta:
        model = ProductionIssue
        fields = ["id", "cost", "lines", "created_at", "reversed", "reversal_reason"]
        read_only_fields = fields

    def get_reversed(self, obj) -> bool:
        return hasattr(obj, "reversal")

    def get_reversal_reason(self, obj) -> str:
        return obj.reversal.reason if hasattr(obj, "reversal") else ""


class CheckSerializer(serializers.ModelSerializer):
    class Meta:
        model = QualityCheck
        fields = ["id", "checked_quantity", "rejected_quantity", "passed", "notes", "created_at"]
        read_only_fields = fields


class ProductionOrderSerializer(serializers.ModelSerializer):
    components = OrderComponentSerializer(many=True, read_only=True)
    issues = IssueSerializer(many=True, read_only=True)
    checks = CheckSerializer(many=True, read_only=True)
    bom_code = serializers.CharField(source="bom.code", read_only=True)
    output_sku = serializers.CharField(source="output_variant.sku", read_only=True)
    unit_cost = serializers.SerializerMethodField()
    requires_quality_check = serializers.BooleanField(source="bom.requires_quality_check", read_only=True)

    class Meta:
        model = ProductionOrder
        fields = ["id", "company", "branch", "reference", "bom", "bom_code", "output_variant", "output_sku", "planned_quantity", "status", "source_location",
                  "output_location", "memo", "materials_cost", "conversion_cost", "good_quantity", "rejected_quantity", "unit_cost", "requires_quality_check",
                  "cancel_reason", "created_at", "components", "issues", "checks"]
        read_only_fields = fields

    def get_unit_cost(self, obj) -> str | None:
        r = next((x for x in obj.receipts.all() if not hasattr(x, "reversal")), None)
        return str(r.unit_cost) if r else None


class ProductionOrderCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    bom = serializers.IntegerField()
    planned_quantity = serializers.CharField(max_length=24)
    source_location = serializers.IntegerField()
    output_location = serializers.IntegerField()
    client_key = serializers.CharField(max_length=64)
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class IssueLineSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=24)


class IssueCreateSerializer(serializers.Serializer):
    client_key = serializers.CharField(max_length=64)
    lines = IssueLineSerializer(many=True)


class IssueReverseSerializer(serializers.Serializer):
    issue = serializers.IntegerField()
    reason = serializers.CharField(max_length=500)


class MfgReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class CheckCreateSerializer(serializers.Serializer):
    checked_quantity = serializers.CharField(max_length=24)
    rejected_quantity = serializers.CharField(max_length=24, required=False, default="0")
    passed = serializers.BooleanField()
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class CompleteSerializer(serializers.Serializer):
    good_quantity = serializers.CharField(max_length=24)
    rejected_quantity = serializers.CharField(max_length=24, required=False, default="0")
    conversion_cost = serializers.CharField(max_length=24, required=False, default="0")


class MfgAccountsSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    inventory = serializers.IntegerField()
    wip = serializers.IntegerField()
    conversion = serializers.IntegerField()
