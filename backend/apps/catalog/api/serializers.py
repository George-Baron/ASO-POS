from __future__ import annotations

from rest_framework import serializers

from apps.catalog.models import Barcode, Batch, Brand, Category, Packaging, Product, Unit, Variant
from apps.core.api.serializers import ScopedPKField
from apps.core.models import Company


class _Base(serializers.ModelSerializer):
    class Meta:
        validators: list = []  # uniqueness is enforced (with clear error codes) by the service layer


class UnitSerializer(_Base):
    company = ScopedPKField(queryset=Company.objects)

    class Meta(_Base.Meta):
        model = Unit
        fields = ["id", "company", "code", "name", "allows_fraction", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]
        extra_kwargs = {"allows_fraction": {"required": False}}


class BrandSerializer(_Base):
    company = ScopedPKField(queryset=Company.objects)

    class Meta(_Base.Meta):
        model = Brand
        fields = ["id", "company", "name", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class CategorySerializer(_Base):
    company = ScopedPKField(queryset=Company.objects)
    parent = ScopedPKField(queryset=Category.objects, required=False, allow_null=True)

    class Meta(_Base.Meta):
        model = Category
        fields = ["id", "company", "parent", "code", "name", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class BarcodeSerializer(_Base):
    variant = ScopedPKField(queryset=Variant.objects)
    variant_sku = serializers.CharField(source="variant.sku", read_only=True)

    class Meta(_Base.Meta):
        model = Barcode
        fields = ["id", "company", "variant", "variant_sku", "code", "is_primary", "pack_quantity", "created_at"]
        read_only_fields = ["id", "company", "created_at"]
        extra_kwargs = {"pack_quantity": {"required": False}, "is_primary": {"required": False}}


class PackagingSerializer(_Base):
    variant = ScopedPKField(queryset=Variant.objects)
    variant_sku = serializers.CharField(source="variant.sku", read_only=True)
    barcode = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=64,
                                    help_text="Optional scan code for the pack; it must be unique like any barcode.")
    barcode_code = serializers.CharField(source="barcode.code", read_only=True, default=None)
    reason = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=500,
                                   help_text="Required when the pack size (factor) changes; kept in the audit trail.")

    class Meta(_Base.Meta):
        model = Packaging
        fields = ["id", "company", "variant", "variant_sku", "name", "code", "factor", "barcode", "barcode_code", "reason",
                  "purchase_allowed", "sales_allowed", "default_sales", "default_purchase", "is_active", "created_at"]
        read_only_fields = ["id", "company", "created_at"]
        extra_kwargs = {k: {"required": False} for k in ("purchase_allowed", "sales_allowed", "default_sales", "default_purchase", "is_active")}


def _children(obj, name: str):
    """Children of an object the caller can already see (same company). Uses the prefetch when the view made one."""
    cache = getattr(obj, "_prefetched_objects_cache", {})
    return list(cache[name]) if name in cache else list(getattr(obj, name).unscoped())


class _NestedBarcode(serializers.ModelSerializer):
    class Meta:
        model = Barcode
        fields = ["id", "code", "is_primary", "pack_quantity"]


class VariantSerializer(_Base):
    product = ScopedPKField(queryset=Product.objects)
    barcodes = serializers.SerializerMethodField()

    def get_barcodes(self, obj) -> list[dict]:
        return _NestedBarcode(_children(obj, "barcodes"), many=True).data

    class Meta(_Base.Meta):
        model = Variant
        fields = ["id", "company", "product", "sku", "name", "attributes", "is_default", "is_active", "barcodes", "created_at"]
        read_only_fields = ["id", "company", "is_default", "created_at"]


class _NestedVariant(serializers.ModelSerializer):
    barcodes = serializers.SerializerMethodField()

    def get_barcodes(self, obj) -> list[dict]:
        return _NestedBarcode(_children(obj, "barcodes"), many=True).data

    class Meta:
        model = Variant
        fields = ["id", "sku", "name", "is_default", "is_active", "barcodes"]


class ProductSerializer(_Base):
    company = ScopedPKField(queryset=Company.objects)
    unit = ScopedPKField(queryset=Unit.objects)
    category = ScopedPKField(queryset=Category.objects, required=False, allow_null=True)
    brand = ScopedPKField(queryset=Brand.objects, required=False, allow_null=True)
    sku = serializers.CharField(write_only=True, required=False, help_text="SKU of the default variant (create only).")
    variants = serializers.SerializerMethodField()

    def get_variants(self, obj) -> list[dict]:
        return _NestedVariant(_children(obj, "variants"), many=True).data

    class Meta(_Base.Meta):
        model = Product
        fields = ["id", "company", "name", "description", "kind", "category", "brand", "unit", "track_batches",
                  "track_expiry", "allow_negative_stock", "vat_class", "online", "is_active", "sku", "variants", "created_at"]
        read_only_fields = ["id", "created_at"]


class BatchSerializer(_Base):
    variant = ScopedPKField(queryset=Variant.objects)

    class Meta(_Base.Meta):
        model = Batch
        fields = ["id", "company", "variant", "batch_number", "manufactured_on", "expiry_on", "is_active", "created_at"]
        read_only_fields = ["id", "company", "created_at"]


class ScanResultSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    product = serializers.IntegerField()
    sku = serializers.CharField()
    product_name = serializers.CharField()
    is_active = serializers.BooleanField()
    matched_on = serializers.ChoiceField(choices=["barcode", "sku"])
    pack_quantity = serializers.DecimalField(max_digits=20, decimal_places=4)
