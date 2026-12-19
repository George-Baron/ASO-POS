"""Packaging (doc 28): the packs a variant is bought and sold in. Stock stays in base units; a pack only says how many."""

from __future__ import annotations

from django.db import models
from django.db.models.functions import Lower

from apps.catalog.models.catalogue import Barcode, CatalogModel, Variant, normalise_code


class Packaging(CatalogModel):
    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, related_name="packagings")
    name = models.CharField(max_length=80)  # "Carton of 144"
    code = models.CharField(max_length=40)
    factor = models.DecimalField(max_digits=20, decimal_places=4)  # base units in one pack
    # A pack's barcode is an ordinary catalogue barcode (carrying the factor), so one rule keeps every scan code unique.
    barcode = models.OneToOneField(Barcode, null=True, blank=True, on_delete=models.PROTECT, related_name="packaging")
    purchase_allowed = models.BooleanField(default=True)
    sales_allowed = models.BooleanField(default=True)
    default_sales = models.BooleanField(default=False)
    default_purchase = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["variant_id", "factor", "id"]
        constraints = [
            models.UniqueConstraint(Lower("code"), "company", name="uniq_packaging_code_per_company"),
            models.CheckConstraint(condition=models.Q(factor__gt=0), name="packaging_factor_positive"),
            models.UniqueConstraint(fields=["variant"], condition=models.Q(default_sales=True), name="one_default_sales_pack"),
            models.UniqueConstraint(fields=["variant"], condition=models.Q(default_purchase=True), name="one_default_purchase_pack"),
            models.CheckConstraint(condition=~models.Q(default_sales=True) | models.Q(sales_allowed=True), name="default_sales_pack_may_be_sold"),
            models.CheckConstraint(condition=~models.Q(default_purchase=True) | models.Q(purchase_allowed=True), name="default_purchase_pack_may_be_bought"),
        ]

    def save(self, *args, **kwargs):
        self.code = normalise_code(self.code)
        self._same_company(self.variant, "Variant")
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name


def _trim(d) -> str:
    s = format(d.normalize(), "f")
    return s


def backfill_packagings(PackagingModel, BarcodeModel, company_id: int | None = None) -> int:
    """Old-style pack barcodes (a barcode with a pack quantity other than 1) become pack records. Safe to run again."""
    def mgr(model):  # real models are scope-guarded; the historical models a migration passes are plain
        m = model.objects
        return m.unscoped() if hasattr(m, "unscoped") else m.all()

    qs = mgr(BarcodeModel).exclude(pack_quantity=1).filter(packaging__isnull=True).select_related("variant")
    if company_id is not None:
        qs = qs.filter(company_id=company_id)
    made = 0
    for bc in qs.order_by("id"):
        base = f"Pack of {_trim(bc.pack_quantity)}"
        code = f"{bc.variant.sku}-X{_trim(bc.pack_quantity)}"
        if mgr(PackagingModel).filter(company_id=bc.company_id, code__iexact=code).exists():
            code = f"{code}-{bc.pk}"
        mgr(PackagingModel).create(company_id=bc.company_id, variant_id=bc.variant_id, name=base, code=code,
                                      factor=bc.pack_quantity, barcode=bc)
        made += 1
    return made
