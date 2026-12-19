"""Catalogue models (doc 16 step 2). Company-wide master data: branch staff can see it, only company-level roles manage it.

Codes are normalised on save (SKU and batch number upper-cased, everything trimmed) and uniqueness is enforced by
the database, so a duplicate cannot slip in by any route. The cross-check that a SKU and a barcode never share a
value (so a scan is unambiguous) lives in the service layer.
"""

from __future__ import annotations

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import Lower

from apps.core.exceptions import ValidationFailure
from apps.core.models import ScopedModel
from apps.core.models.scoping import TimeStamped


def normalise_code(value: str, *, upper: bool = False) -> str:
    value = (value or "").strip()
    return value.upper() if upper else value


class CatalogModel(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"  # branch-only users still see the company's catalogue

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True

    def _same_company(self, other, label: str) -> None:
        if other is not None and other.company_id != self.company_id:
            raise ValidationFailure(f"{label} belongs to a different company.", code="company_mismatch")


class Unit(CatalogModel):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)
    # Whether a quantity of this unit may have a fractional part (kilograms, litres: yes; pieces: no). The stock ledger
    # is in this unit, so a pack that would turn into a fraction of a piece is refused when this is off.
    allows_fraction = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("code"), "company", name="uniq_unit_code_per_company")]

    def save(self, *args, **kwargs):
        self.code = normalise_code(self.code)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.code


class Category(CatalogModel):
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "categories"
        constraints = [models.UniqueConstraint(Lower("code"), "company", name="uniq_category_code_per_company")]

    def save(self, *args, **kwargs):
        self.code = normalise_code(self.code)
        self._same_company(self.parent, "Parent category")
        super().save(*args, **kwargs)


class Brand(CatalogModel):
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("name"), "company", name="uniq_brand_name_per_company")]

    def save(self, *args, **kwargs):
        self.name = normalise_code(self.name)
        super().save(*args, **kwargs)


class Product(CatalogModel):
    GOODS, SERVICE = "goods", "service"
    KINDS = [(GOODS, "Goods"), (SERVICE, "Service")]

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=10, choices=KINDS, default=GOODS)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.PROTECT, related_name="products")
    brand = models.ForeignKey(Brand, null=True, blank=True, on_delete=models.PROTECT, related_name="products")
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="products")
    track_batches = models.BooleanField(default=False)
    track_expiry = models.BooleanField(default=False)
    # Stock may go below zero for this product (e.g. an offline sale of an item the server thinks is out). Off by default.
    allow_negative_stock = models.BooleanField(default=False)
    # How VAT treats this product when the company charges VAT: standard rate, zero-rated (charged at 0%) or exempt. Which
    # class a product falls in is the accountant's call; the system only applies it.
    VAT_CLASSES = [("standard", "Standard rate"), ("zero", "Zero-rated"), ("exempt", "Exempt")]
    vat_class = models.CharField(max_length=10, choices=VAT_CLASSES, default="standard")
    # Shown in the online shop when the company's store is switched on. Off until someone chooses to sell it online.
    online = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~models.Q(track_expiry=True) | models.Q(track_batches=True),
                                   name="product_expiry_needs_batches"),
            models.CheckConstraint(condition=models.Q(kind="goods") | (models.Q(track_batches=False) & models.Q(track_expiry=False)),
                                   name="product_service_not_tracked"),
        ]

    def save(self, *args, **kwargs):
        for obj, label in ((self.category, "Category"), (self.brand, "Brand"), (self.unit, "Unit")):
            self._same_company(obj, label)
        super().save(*args, **kwargs)

    def default_variant(self) -> Variant:
        return Variant.objects.unscoped().get(product=self, is_default=True)


class Variant(CatalogModel):
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="variants")
    sku = models.CharField(max_length=60)
    name = models.CharField(max_length=200, blank=True)  # e.g. "Large / Blue"; blank for the default variant
    attributes = models.JSONField(default=dict, blank=True)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "sku"], name="uniq_sku_per_company"),
            models.CheckConstraint(condition=~models.Q(sku=""), name="variant_sku_not_blank"),
            models.UniqueConstraint(fields=["product"], condition=models.Q(is_default=True), name="one_default_variant"),
        ]

    def save(self, *args, **kwargs):
        self.sku = normalise_code(self.sku, upper=True)
        self._same_company(self.product, "Product")
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.sku


class Barcode(CatalogModel):
    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, related_name="barcodes")
    code = models.CharField(max_length=60)
    is_primary = models.BooleanField(default=False)
    pack_quantity = models.DecimalField(max_digits=20, decimal_places=4, default=1, validators=[MinValueValidator(0)])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uniq_barcode_per_company"),
            models.CheckConstraint(condition=~models.Q(code=""), name="barcode_not_blank"),
            models.CheckConstraint(condition=models.Q(pack_quantity__gt=0), name="barcode_pack_positive"),
            models.UniqueConstraint(fields=["variant"], condition=models.Q(is_primary=True), name="one_primary_barcode"),
        ]

    def save(self, *args, **kwargs):
        self.code = normalise_code(self.code)
        self._same_company(self.variant, "Variant")
        super().save(*args, **kwargs)


class Batch(CatalogModel):
    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, related_name="batches")
    batch_number = models.CharField(max_length=60)
    manufactured_on = models.DateField(null=True, blank=True)
    expiry_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "batches"
        constraints = [
            models.UniqueConstraint(fields=["variant", "batch_number"], name="uniq_batch_per_variant"),
            models.CheckConstraint(condition=~models.Q(batch_number=""), name="batch_number_not_blank"),
            models.CheckConstraint(
                condition=models.Q(expiry_on__isnull=True) | models.Q(manufactured_on__isnull=True)
                | models.Q(expiry_on__gte=models.F("manufactured_on")), name="batch_expiry_after_manufacture"),
        ]

    def save(self, *args, **kwargs):
        self.batch_number = normalise_code(self.batch_number, upper=True)
        self._same_company(self.variant, "Variant")
        super().save(*args, **kwargs)
