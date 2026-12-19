"""Catalogue writes (the only public mutation API of the catalog module). Every write checks permission, runs in one
transaction, maps database uniqueness violations to clean domain errors and writes a document-level audit row."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.catalog.models import Barcode, Batch, Brand, Category, Product, Unit, Variant, normalise_code
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac

PRODUCT_MANAGE = "catalog.product.manage"
STRUCTURE_MANAGE = "catalog.category.manage"  # categories, brands, units
BATCH_MANAGE = "catalog.batch.manage"

_CONSTRAINT_ERRORS = {
    "uniq_sku_per_company": ("duplicate_sku", "That SKU is already used by another variant."),
    "uniq_barcode_per_company": ("duplicate_barcode", "That barcode is already assigned."),
    "uniq_batch_per_variant": ("duplicate_batch", "That batch number already exists for this variant."),
    "uniq_unit_code_per_company": ("duplicate_code", "A unit with that code already exists."),
    "uniq_packaging_code_per_company": ("duplicate_packaging_code", "A pack with that code already exists."),
    "uniq_category_code_per_company": ("duplicate_code", "A category with that code already exists."),
    "uniq_brand_name_per_company": ("duplicate_name", "A brand with that name already exists."),
}


@contextmanager
def _unique(*, lock_company: int | None = None):
    """One transaction (savepoint when nested); uniqueness violations become Conflicts. Locking the company row
    serialises writers of scan codes so the SKU/barcode cross-check cannot race."""
    try:
        with transaction.atomic():
            if lock_company is not None:
                Company.objects.unscoped().select_for_update().get(pk=lock_company)
            yield
    except IntegrityError as e:
        text = str(e)
        for name, (code, msg) in _CONSTRAINT_ERRORS.items():
            if name in text:
                raise Conflict(msg, code=code) from e
        raise


def _created(obj, actor) -> None:
    audit.record(action=f"catalog.{obj._meta.model_name}.create", actor=actor, obj=obj, after=audit.snapshot(obj))


def _updated(obj, before, actor) -> None:
    audit.record(action=f"catalog.{obj._meta.model_name}.update", actor=actor, obj=obj, before=before,
                 after=audit.snapshot(obj))


def _decimal(value, label: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None


# --- structure: units, categories, brands -----------------------------------------------------------------
def create_unit(*, actor, company: Company, code: str, name: str, allows_fraction: bool = True) -> Unit:
    rbac.require_perm(actor, STRUCTURE_MANAGE, company.pk)
    if not normalise_code(code):
        raise ValidationFailure("A unit code is required.", code="code_required")
    with _unique():
        unit = Unit.objects.unscoped().create(company=company, code=code, name=name, allows_fraction=allows_fraction)
        _created(unit, actor)
    return unit


def create_brand(*, actor, company: Company, name: str) -> Brand:
    rbac.require_perm(actor, STRUCTURE_MANAGE, company.pk)
    if not normalise_code(name):
        raise ValidationFailure("A brand name is required.", code="name_required")
    with _unique():
        brand = Brand.objects.unscoped().create(company=company, name=name)
        _created(brand, actor)
    return brand


def create_category(*, actor, company: Company, code: str, name: str, parent: Category | None = None) -> Category:
    rbac.require_perm(actor, STRUCTURE_MANAGE, company.pk)
    if not normalise_code(code):
        raise ValidationFailure("A category code is required.", code="code_required")
    with _unique():
        cat = Category.objects.unscoped().create(company=company, code=code, name=name, parent=parent)
        _created(cat, actor)
    return cat


def update_category(*, actor, category: Category, **fields) -> Category:
    rbac.require_perm(actor, STRUCTURE_MANAGE, category.company_id)
    allowed = {"name", "code", "parent", "is_active"}
    if set(fields) - allowed:
        raise ValidationFailure(f"Cannot change: {', '.join(sorted(set(fields) - allowed))}.", code="immutable_field")
    parent = fields.get("parent")
    node = parent
    while node is not None:  # walk up from the proposed parent: meeting ourselves means a cycle
        if node.pk == category.pk:
            raise ValidationFailure("A category cannot be moved under itself or its own descendant.", code="category_cycle")
        node = node.parent
    before = audit.snapshot(category)
    with _unique():
        for k, v in fields.items():
            setattr(category, k, v)
        category.save()
        _updated(category, before, actor)
    return category


# --- scan-code rules ----------------------------------------------------------------------------------------
def _clash_with_barcode(company_id: int, sku: str, exclude_variant_id: int | None = None) -> None:
    qs = Barcode.objects.unscoped().filter(company_id=company_id, code=sku)
    if exclude_variant_id is not None:
        qs = qs.exclude(variant_id=exclude_variant_id)
    if qs.exists():
        raise Conflict(f"{sku} is already used as a barcode, so it cannot also be a SKU.", code="scan_code_clash")


# --- products and variants ---------------------------------------------------------------------------------
def _check_tracking(kind: str, track_batches: bool, track_expiry: bool) -> None:
    if track_expiry and not track_batches:
        raise ValidationFailure("Expiry tracking needs batch tracking.", code="expiry_needs_batches")
    if kind == Product.SERVICE and (track_batches or track_expiry):
        raise ValidationFailure("A service cannot be batch or expiry tracked.", code="service_not_tracked")


def create_product(*, actor, company: Company, name: str, unit: Unit, sku: str, kind: str = Product.GOODS,
                   category: Category | None = None, brand: Brand | None = None, description: str = "",
                   track_batches: bool = False, track_expiry: bool = False,
                   allow_negative_stock: bool = False) -> Product:
    """Creates the product and its default variant (carrying the SKU) in one transaction."""
    rbac.require_perm(actor, PRODUCT_MANAGE, company.pk)
    sku = normalise_code(sku, upper=True)
    if not sku:
        raise ValidationFailure("A SKU is required.", code="sku_required")
    if kind not in {Product.GOODS, Product.SERVICE}:
        raise ValidationFailure("Unknown product kind.", code="bad_kind")
    _check_tracking(kind, track_batches, track_expiry)
    with _unique(lock_company=company.pk):
        _clash_with_barcode(company.pk, sku)
        product = Product.objects.unscoped().create(
            company=company, name=name, unit=unit, kind=kind, category=category, brand=brand,
            description=description, track_batches=track_batches, track_expiry=track_expiry,
            allow_negative_stock=allow_negative_stock)
        variant = Variant.objects.unscoped().create(company=company, product=product, sku=sku, is_default=True)
        _created(product, actor)
        _created(variant, actor)
    return product


_PRODUCT_EDITABLE = {"name", "description", "category", "brand", "track_batches", "track_expiry", "is_active",
                     "allow_negative_stock"}


def update_product(*, actor, product: Product, **fields) -> Product:
    rbac.require_perm(actor, PRODUCT_MANAGE, product.company_id)
    locked = set(fields) - _PRODUCT_EDITABLE
    if locked:  # unit and kind decide how stock is counted: fixed once the product exists
        raise ValidationFailure(f"Cannot change: {', '.join(sorted(locked))}.", code="immutable_field")
    track_batches = fields.get("track_batches", product.track_batches)
    track_expiry = fields.get("track_expiry", product.track_expiry)
    _check_tracking(product.kind, track_batches, track_expiry)
    if product.track_batches and not track_batches and Batch.objects.unscoped().filter(variant__product=product).exists():
        raise ValidationFailure("Batches already exist; batch tracking cannot be switched off.", code="batches_exist")
    before = audit.snapshot(product)
    with _unique():
        for k, v in fields.items():
            setattr(product, k, v)
        product.save()
        _updated(product, before, actor)
    return product


def add_variant(*, actor, product: Product, sku: str, name: str = "", attributes: dict | None = None) -> Variant:
    rbac.require_perm(actor, PRODUCT_MANAGE, product.company_id)
    sku = normalise_code(sku, upper=True)
    if not sku:
        raise ValidationFailure("A SKU is required.", code="sku_required")
    with _unique(lock_company=product.company_id):
        _clash_with_barcode(product.company_id, sku)
        variant = Variant.objects.unscoped().create(company_id=product.company_id, product=product, sku=sku,
                                                    name=name, attributes=attributes or {})
        _created(variant, actor)
    return variant


def set_variant_active(*, actor, variant: Variant, active: bool) -> Variant:
    """Variants are deactivated, never deleted; their SKU and barcodes stay reserved."""
    rbac.require_perm(actor, PRODUCT_MANAGE, variant.company_id)
    before = audit.snapshot(variant)
    with transaction.atomic():
        variant.is_active = active
        variant.save()
        _updated(variant, before, actor)
    return variant


# --- barcodes ----------------------------------------------------------------------------------------------
def add_barcode(*, actor, variant: Variant, code: str, pack_quantity=1) -> Barcode:
    rbac.require_perm(actor, PRODUCT_MANAGE, variant.company_id)
    code = normalise_code(code)
    if not code:
        raise ValidationFailure("A barcode is required.", code="barcode_required")
    qty = _decimal(pack_quantity, "Pack quantity")
    if qty <= 0:
        raise ValidationFailure("Pack quantity must be greater than zero.", code="bad_pack_quantity")
    with _unique(lock_company=variant.company_id):
        other_sku = Variant.objects.unscoped().filter(company_id=variant.company_id, sku=code.upper()).exclude(pk=variant.pk)
        if other_sku.exists():
            raise Conflict(f"{code} is another variant's SKU, so it cannot also be a barcode.", code="scan_code_clash")
        first = not Barcode.objects.unscoped().filter(variant=variant).exists()
        barcode = Barcode.objects.unscoped().create(company_id=variant.company_id, variant=variant, code=code,
                                                    pack_quantity=qty, is_primary=first)
        _created(barcode, actor)
    return barcode


def set_primary_barcode(*, actor, barcode: Barcode) -> Barcode:
    rbac.require_perm(actor, PRODUCT_MANAGE, barcode.company_id)
    with transaction.atomic():
        Barcode.objects.unscoped().select_for_update().filter(variant_id=barcode.variant_id)  # lock ordering
        before = audit.snapshot(barcode)
        Barcode.objects.unscoped().filter(variant_id=barcode.variant_id, is_primary=True).exclude(pk=barcode.pk).update(is_primary=False)
        barcode.is_primary = True
        barcode.save()
        _updated(barcode, before, actor)
    return barcode


# --- batches -----------------------------------------------------------------------------------------------
def create_batch(*, actor, variant: Variant, batch_number: str, manufactured_on: date | None = None,
                 expiry_on: date | None = None) -> Batch:
    rbac.require_perm(actor, BATCH_MANAGE, variant.company_id)
    product = variant.product
    if not product.track_batches:
        raise ValidationFailure("This product is not batch tracked.", code="not_batch_tracked")
    if product.track_expiry and expiry_on is None:
        raise ValidationFailure("This product is expiry tracked: an expiry date is required.", code="expiry_required")
    if not normalise_code(batch_number):
        raise ValidationFailure("A batch number is required.", code="batch_required")
    if manufactured_on and expiry_on and expiry_on < manufactured_on:
        raise ValidationFailure("Expiry cannot be before the manufacture date.", code="bad_dates")
    with _unique():
        batch = Batch.objects.unscoped().create(company_id=variant.company_id, variant=variant,
                                                batch_number=batch_number, manufactured_on=manufactured_on,
                                                expiry_on=expiry_on)
        _created(batch, actor)
    return batch


# --- small edits used by the API -------------------------------------------------------------------------------
def _edit(obj, fields: dict, allowed: set[str], actor, perm: str) -> None:
    rbac.require_perm(actor, perm, obj.company_id)
    locked = set(fields) - allowed
    if locked:
        raise ValidationFailure(f"Cannot change: {', '.join(sorted(locked))}.", code="immutable_field")
    before = audit.snapshot(obj)
    with _unique():
        for k, v in fields.items():
            setattr(obj, k, v)
        obj.save()
        _updated(obj, before, actor)


def update_unit(*, actor, unit: Unit, **fields) -> Unit:
    _edit(unit, fields, {"code", "name", "is_active", "allows_fraction"}, actor, STRUCTURE_MANAGE)
    return unit


def update_brand(*, actor, brand: Brand, **fields) -> Brand:
    _edit(brand, fields, {"name", "is_active"}, actor, STRUCTURE_MANAGE)
    return brand


def update_variant(*, actor, variant: Variant, **fields) -> Variant:
    _edit(variant, fields, {"name", "attributes", "is_active"}, actor, PRODUCT_MANAGE)
    return variant


def update_batch(*, actor, batch: Batch, **fields) -> Batch:
    product = batch.variant.product
    exp = fields.get("expiry_on", batch.expiry_on)
    mfd = fields.get("manufactured_on", batch.manufactured_on)
    if product.track_expiry and exp is None:
        raise ValidationFailure("This product is expiry tracked: an expiry date is required.", code="expiry_required")
    if mfd and exp and exp < mfd:
        raise ValidationFailure("Expiry cannot be before the manufacture date.", code="bad_dates")
    _edit(batch, fields, {"manufactured_on", "expiry_on", "is_active"}, actor, BATCH_MANAGE)
    return batch
