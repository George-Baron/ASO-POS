"""Pack lookups and the one conversion rule. Other modules call these (never the model) to turn packs into base units."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from apps.catalog.models import Packaging, Variant
from apps.core.exceptions import ValidationFailure

FOUR = Decimal("0.0001")
ONE = Decimal(1)


@dataclass(frozen=True)
class PackInfo:
    packaging_id: int | None  # None is the base unit
    name: str
    code: str
    factor: Decimal
    is_base: bool = False
    barcode: str | None = None
    purchase_allowed: bool = True
    sales_allowed: bool = True
    default_sales: bool = False
    default_purchase: bool = False
    allows_fraction: bool = True
    is_active: bool = True


def info_of(p: Packaging) -> PackInfo:
    return PackInfo(p.pk, p.name, p.code, p.factor, False, p.barcode.code if p.barcode_id else None, p.purchase_allowed,
                    p.sales_allowed, p.default_sales, p.default_purchase, p.variant.product.unit.allows_fraction, p.is_active)


def get_pack(company_id: int, variant_id: int, packaging_id: int | None, *, usage: str | None = None, allow_inactive: bool = False) -> PackInfo:
    """The pack a document line names, checked: it must belong to the variant, be active (unless an old document is
    being shown) and be allowed for this use ("sales" or "purchase"). No pack means the base unit, factor 1."""
    v = Variant.objects.unscoped().select_related("product__unit").filter(pk=variant_id, company_id=company_id).first()
    if v is None:
        raise ValidationFailure("Unknown product variant.", code="unknown_variant")
    unit = v.product.unit
    if packaging_id is None:
        return PackInfo(None, unit.name, unit.code, ONE, True, None, True, True, False, False, unit.allows_fraction, True)
    p = Packaging.objects.unscoped().select_related("barcode", "variant__product__unit").filter(pk=packaging_id, variant_id=variant_id, company_id=company_id).first()
    if p is None:
        raise ValidationFailure("Unknown packaging for this product.", code="unknown_packaging")
    if not p.is_active and not allow_inactive:
        raise ValidationFailure(f"{p.name} is switched off, so it cannot be used on a new document.", code="packaging_inactive")
    if usage == "sales" and not p.sales_allowed:
        raise ValidationFailure(f"{p.name} cannot be sold.", code="packaging_not_for_sale")
    if usage == "purchase" and not p.purchase_allowed:
        raise ValidationFailure(f"{p.name} cannot be bought.", code="packaging_not_for_purchase")
    return info_of(p)


def to_base(quantity: Decimal, factor: Decimal, *, allow_fraction: bool = True) -> Decimal:
    """Base units in ``quantity`` packs: exactly quantity x factor. Refused rather than rounded when the result needs
    more than four decimals, or has a fraction where the base unit cannot be split."""
    exact = Decimal(quantity) * Decimal(factor)
    base = exact.quantize(FOUR)
    if base != exact:
        raise ValidationFailure("That quantity of this pack does not come to a whole number of base units to 4 decimals.", code="base_quantity_precision")
    if not allow_fraction and base != base.to_integral_value():
        raise ValidationFailure("That quantity comes to a fraction of a unit that cannot be split.", code="fractional_base_quantity")
    return base


def packs_for_variants(variant_ids, *, usage: str | None = "sales") -> dict[int, list[PackInfo]]:
    """Active packs per variant, for screens and the till. ``usage`` None lists every active pack."""
    qs = Packaging.objects.unscoped().filter(variant_id__in=set(variant_ids), is_active=True).select_related("barcode", "variant__product__unit")
    if usage == "sales":
        qs = qs.filter(sales_allowed=True)
    elif usage == "purchase":
        qs = qs.filter(purchase_allowed=True)
    out: dict[int, list[PackInfo]] = {}
    for p in qs.order_by("factor", "id"):
        out.setdefault(p.variant_id, []).append(info_of(p))
    return out
