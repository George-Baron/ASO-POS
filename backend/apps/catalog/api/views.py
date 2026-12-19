from __future__ import annotations

from datetime import date

from django.db.models import Prefetch, Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.catalog.models import Barcode, Batch, Brand, Category, Packaging, Product, Unit, Variant
from apps.catalog.selectors import catalogue as sel
from apps.catalog.services import catalogue as svc
from apps.catalog.services import packaging as pack_svc
from apps.core.api.permissions import ActionPermission
from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.services import rbac

from . import serializers as s


class CatalogViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                     mixins.UpdateModelMixin, ScopedViewSet):
    """Reads are scoped; every write goes through ``services.catalogue`` (permission, transaction, audit)."""

    http_method_names = ["get", "post", "patch", "head", "options"]

    def create_via_service(self, data: dict):
        raise NotImplementedError

    def update_via_service(self, obj, data: dict):
        raise NotImplementedError

    def perform_create(self, serializer):
        data = dict(serializer.validated_data)
        data.pop("is_active", None)  # the screens send it on create; a new record is always active
        serializer.instance = self.create_via_service(data)

    def perform_update(self, serializer):
        serializer.instance = self.update_via_service(serializer.instance, dict(serializer.validated_data))


class UnitViewSet(CatalogViewSet):
    model, serializer_class = Unit, s.UnitSerializer
    permission_map = {"list": "catalog.category.view", "retrieve": "catalog.category.view",
                      "create": "catalog.category.manage", "partial_update": "catalog.category.manage"}

    def create_via_service(self, d):
        return svc.create_unit(actor=self.request.user, **d)

    def update_via_service(self, obj, d):
        d.pop("company", None)
        return svc.update_unit(actor=self.request.user, unit=obj, **d)


class BrandViewSet(CatalogViewSet):
    model, serializer_class = Brand, s.BrandSerializer
    permission_map = UnitViewSet.permission_map

    def create_via_service(self, d):
        return svc.create_brand(actor=self.request.user, **d)

    def update_via_service(self, obj, d):
        d.pop("company", None)
        return svc.update_brand(actor=self.request.user, brand=obj, **d)


class CategoryViewSet(CatalogViewSet):
    model, serializer_class = Category, s.CategorySerializer
    permission_map = UnitViewSet.permission_map

    def create_via_service(self, d):
        return svc.create_category(actor=self.request.user, **d)

    def update_via_service(self, obj, d):
        d.pop("company", None)
        return svc.update_category(actor=self.request.user, category=obj, **d)


class ProductViewSet(CatalogViewSet):
    model, serializer_class = Product, s.ProductSerializer
    permission_map = {"list": "catalog.product.view", "retrieve": "catalog.product.view",
                      "create": "catalog.product.manage", "partial_update": "catalog.product.manage"}

    def get_queryset(self):
        qs = super().get_queryset().select_related("unit", "category", "brand").prefetch_related(
            Prefetch("variants", queryset=Variant.objects.unscoped().prefetch_related(
                Prefetch("barcodes", queryset=Barcode.objects.unscoped()))))
        p = self.request.query_params
        if q := p.get("q", "").strip():
            qs = qs.filter(Q(name__icontains=q) | Q(variants__sku__icontains=q) | Q(variants__barcodes__code=q)).distinct()
        if cat := p.get("category"):
            qs = qs.filter(category_id=cat)
        if p.get("active") in {"true", "false"}:
            qs = qs.filter(is_active=p["active"] == "true")
        return qs

    def create_via_service(self, d):
        if not d.get("sku"):
            raise ValidationFailure("A SKU is required.", code="sku_required")
        return svc.create_product(actor=self.request.user, **d)

    def update_via_service(self, obj, d):
        if "sku" in d or "company" in d:
            raise ValidationFailure("SKU and company cannot be changed here.", code="immutable_field")
        return svc.update_product(actor=self.request.user, product=obj, **d)


class VariantViewSet(CatalogViewSet):
    model, serializer_class = Variant, s.VariantSerializer
    permission_map = ProductViewSet.permission_map

    def get_queryset(self):
        qs = super().get_queryset().prefetch_related(Prefetch("barcodes", queryset=Barcode.objects.unscoped()))
        return qs.filter(product_id=self.request.query_params["product"]) if "product" in self.request.query_params else qs

    def create_via_service(self, d):
        return svc.add_variant(actor=self.request.user, product=d["product"], sku=d["sku"], name=d.get("name", ""),
                               attributes=d.get("attributes"))

    def update_via_service(self, obj, d):
        if set(d) - {"name", "attributes", "is_active"}:
            raise ValidationFailure("Only name, attributes and active can be changed.", code="immutable_field")
        return svc.update_variant(actor=self.request.user, variant=obj, **d)


class BarcodeViewSet(CatalogViewSet):
    model, serializer_class = Barcode, s.BarcodeSerializer
    permission_map = ProductViewSet.permission_map

    def get_queryset(self):
        qs = super().get_queryset()
        return qs.filter(variant_id=self.request.query_params["variant"]) if "variant" in self.request.query_params else qs

    def create_via_service(self, d):
        return svc.add_barcode(actor=self.request.user, variant=d["variant"], code=d["code"],
                               pack_quantity=d.get("pack_quantity", 1))

    def update_via_service(self, obj, d):
        if set(d) - {"is_primary"} or d.get("is_primary") is not True:
            raise ValidationFailure("Only making a barcode the primary one can be changed.", code="immutable_field")
        return svc.set_primary_barcode(actor=self.request.user, barcode=obj)


class PackagingViewSet(CatalogViewSet):
    """Packs of a variant (carton, dozen). Reads need ``catalog.product.view``; every change needs ``catalog.product.manage``."""

    model, serializer_class = Packaging, s.PackagingSerializer
    permission_map = ProductViewSet.permission_map

    def get_queryset(self):
        qs = super().get_queryset().select_related("variant", "barcode")
        p = self.request.query_params
        if "variant" in p:
            qs = qs.filter(variant_id=p["variant"])
        if p.get("active") in {"true", "false"}:
            qs = qs.filter(is_active=p["active"] == "true")
        return qs.order_by("variant_id", "factor", "id")

    def create_via_service(self, d):
        d.pop("company", None)
        d.pop("reason", None)
        return pack_svc.create_packaging(actor=self.request.user, barcode=d.pop("barcode", "") or None, **d)

    def update_via_service(self, obj, d):
        d.pop("company", None)
        d.pop("variant", None)
        for k in ("code", "barcode"):
            if k in d:
                raise ValidationFailure("The code and scan code of a pack cannot be changed here.", code="immutable_field")
        if "is_active" in d:
            obj = pack_svc.set_active(actor=self.request.user, packaging=obj, active=d.pop("is_active"))
        return pack_svc.update_packaging(actor=self.request.user, packaging=obj, **d) if d else obj


class BatchViewSet(CatalogViewSet):
    model, serializer_class = Batch, s.BatchSerializer
    permission_map = {"list": "catalog.batch.view", "retrieve": "catalog.batch.view",
                      "create": "catalog.batch.manage", "partial_update": "catalog.batch.manage"}

    def get_queryset(self):
        qs = super().get_queryset().select_related("variant")
        p = self.request.query_params
        if "variant" in p:
            qs = qs.filter(variant_id=p["variant"])
        if "expiring_within_days" in p:
            from datetime import timedelta

            today = date.today()
            qs = qs.filter(is_active=True, expiry_on__gte=today, expiry_on__lte=today + timedelta(days=int(p["expiring_within_days"])))
        return qs.order_by("expiry_on", "batch_number")

    def create_via_service(self, d):
        return svc.create_batch(actor=self.request.user, variant=d["variant"], batch_number=d["batch_number"],
                                manufactured_on=d.get("manufactured_on"), expiry_on=d.get("expiry_on"))

    def update_via_service(self, obj, d):
        d.pop("variant", None)
        d.pop("batch_number", None)
        return svc.update_batch(actor=self.request.user, batch=obj, **d)


class ScanView(APIView):
    """Resolve a scanned or typed code to a variant (barcode first, then SKU)."""

    permission_classes = [ActionPermission]
    permission_map = {"get": "catalog.product.view"}
    action = "get"

    def get_permissions(self):
        from rest_framework.permissions import IsAuthenticated

        from apps.core.api.permissions import MfaEnrolmentComplete

        return [IsAuthenticated(), MfaEnrolmentComplete(), ActionPermission()]

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True),
                               OpenApiParameter("code", OpenApiTypes.STR, required=True)],
                   responses={200: s.ScanResultSerializer})
    def get(self, request):
        try:
            company_id = int(request.query_params.get("company", ""))
        except ValueError:
            raise ValidationFailure("company is required.", code="company_required") from None
        rbac.require_perm(request.user, "catalog.product.view", company_id)
        hit = sel.resolve_scan(request.user, company_id, request.query_params.get("code", ""))
        if hit is None:
            raise NotFound("No product matches that code.")
        v = hit.variant
        return Response(s.ScanResultSerializer({"variant": v.pk, "product": v.product_id, "sku": v.sku,
                                                "product_name": v.product.name, "is_active": v.is_active and v.product.is_active,
                                                "matched_on": hit.matched_on, "pack_quantity": hit.pack_quantity}).data,
                        status=status.HTTP_200_OK)
