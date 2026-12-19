"""Packaging writes. Permission, one transaction, clear errors, audited. Factor changes never touch old documents:
every document line keeps a snapshot of the pack name and factor it was made with."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction

from apps.catalog.models import Barcode, Packaging, Variant, normalise_code
from apps.catalog.models.packaging import backfill_packagings
from apps.catalog.services import catalogue as cat
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.services import audit, rbac

FOUR = Decimal("0.0001")


def _factor(value) -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The pack size must be a number.", code="bad_factor") from None
    if not d.is_finite() or d <= 0 or d != d.quantize(FOUR):
        raise ValidationFailure("The pack size must be above zero, with at most 4 decimals.", code="bad_factor")
    return d


def _check_defaults(sales_allowed: bool, purchase_allowed: bool, default_sales: bool, default_purchase: bool) -> None:
    if (default_sales and not sales_allowed) or (default_purchase and not purchase_allowed):
        raise ValidationFailure("A default pack must be allowed for that use.", code="default_not_allowed")


def _new_barcode(variant: Variant, code: str, factor: Decimal) -> Barcode:
    """A pack barcode is a catalogue barcode, so it shares the one uniqueness rule with product barcodes and SKUs."""
    code = normalise_code(code)
    if Variant.objects.unscoped().filter(company_id=variant.company_id, sku=code.upper()).exists():
        raise Conflict(f"{code} is a SKU, so it cannot also be a barcode.", code="scan_code_clash")
    return Barcode.objects.unscoped().create(company_id=variant.company_id, variant=variant, code=code, pack_quantity=factor, is_primary=False)


def _clear_default(variant_id: int, field: str, keep_pk: int | None = None) -> None:
    qs = Packaging.objects.unscoped().filter(variant_id=variant_id, **{field: True})
    if keep_pk:
        qs = qs.exclude(pk=keep_pk)
    qs.update(**{field: False})


def create_packaging(*, actor, variant: Variant, name: str, code: str, factor, barcode: str | None = None, purchase_allowed: bool = True,
                     sales_allowed: bool = True, default_sales: bool = False, default_purchase: bool = False) -> Packaging:
    rbac.require_perm(actor, cat.PRODUCT_MANAGE, variant.company_id)
    name, code = (name or "").strip(), normalise_code(code)
    if not name or not code:
        raise ValidationFailure("A pack needs a name and a code.", code="name_required")
    f = _factor(factor)
    _check_defaults(sales_allowed, purchase_allowed, default_sales, default_purchase)
    with cat._unique(lock_company=variant.company_id):
        if Packaging.objects.unscoped().filter(company_id=variant.company_id, code__iexact=code).exists():
            raise Conflict("A pack with that code already exists.", code="duplicate_packaging_code")
        bc = _new_barcode(variant, barcode, f) if normalise_code(barcode or "") else None
        if default_sales:
            _clear_default(variant.pk, "default_sales")
        if default_purchase:
            _clear_default(variant.pk, "default_purchase")
        p = Packaging.objects.unscoped().create(company_id=variant.company_id, variant=variant, name=name, code=code, factor=f, barcode=bc,
                                                purchase_allowed=purchase_allowed, sales_allowed=sales_allowed,
                                                default_sales=default_sales, default_purchase=default_purchase)
        cat._created(p, actor)
    return p


_EDITABLE = {"name", "factor", "purchase_allowed", "sales_allowed", "default_sales", "default_purchase", "reason"}


def update_packaging(*, actor, packaging: Packaging, **fields) -> Packaging:
    rbac.require_perm(actor, cat.PRODUCT_MANAGE, packaging.company_id)
    if set(fields) - _EDITABLE:
        raise ValidationFailure("Only the name, size and permissions of a pack can be changed.", code="immutable_field")
    reason = (fields.pop("reason", "") or "").strip()
    new_factor = _factor(fields.pop("factor")) if "factor" in fields else None
    if new_factor is not None and new_factor == packaging.factor:
        new_factor = None
    if new_factor is not None and not reason:
        raise ValidationFailure("Say why the pack size is changing.", code="reason_required")
    with cat._unique(lock_company=packaging.company_id):
        p = Packaging.objects.unscoped().select_for_update().get(pk=packaging.pk)
        before = audit.snapshot(p)
        for k, v in fields.items():
            setattr(p, k, v)
        if new_factor is not None:
            p.factor = new_factor
            if p.barcode_id:
                Barcode.objects.unscoped().filter(pk=p.barcode_id).update(pack_quantity=new_factor)
        if not p.name.strip():
            raise ValidationFailure("A pack needs a name.", code="name_required")
        _check_defaults(p.sales_allowed, p.purchase_allowed, p.default_sales, p.default_purchase)
        if p.default_sales:
            _clear_default(p.variant_id, "default_sales", p.pk)
        if p.default_purchase:
            _clear_default(p.variant_id, "default_purchase", p.pk)
        p.save()
        after = audit.snapshot(p)
        if reason:
            after["reason"] = reason
        audit.record(action="catalog.packaging.update", actor=actor, obj=p, before=before, after=after)
    packaging.refresh_from_db()
    return packaging


def set_active(*, actor, packaging: Packaging, active: bool) -> Packaging:
    """Switch a pack off (or on). Old documents keep showing it; new ones refuse it."""
    rbac.require_perm(actor, cat.PRODUCT_MANAGE, packaging.company_id)
    with transaction.atomic():
        p = Packaging.objects.unscoped().select_for_update().get(pk=packaging.pk)
        before = audit.snapshot(p)
        p.is_active = bool(active)
        if not p.is_active:
            p.default_sales = p.default_purchase = False
        p.save()
        audit.record(action="catalog.packaging.update", actor=actor, obj=p, before=before, after=audit.snapshot(p))
    packaging.refresh_from_db()
    return packaging


def backfill_from_barcodes(*, company_id: int | None = None) -> int:
    return backfill_packagings(Packaging, Barcode, company_id)
