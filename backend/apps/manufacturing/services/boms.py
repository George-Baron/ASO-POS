"""Bills of materials: what goes into one run of a product."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.catalog.models import Variant
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.manufacturing.models import Bom, BomComponent

MANAGE = "manufacturing.bom.manage"
FOUR = Decimal("0.0001")


@dataclass(frozen=True)
class ComponentIn:
    variant_id: int
    quantity: Decimal | str
    scrap_percent: Decimal | str = 0


def qty(value, label: str, *, allow_zero=False) -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_quantity") from None
    if not d.is_finite() or d < 0 or (d == 0 and not allow_zero) or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} must be above zero, with at most 4 decimals.", code="bad_quantity")
    return d


def _check(company: Company, output_variant_id: int, output_quantity, components: list[ComponentIn]):
    out_q = qty(output_quantity, "Output quantity")
    if not components:
        raise ValidationFailure("A recipe needs at least one material.", code="no_components")
    ids = [c.variant_id for c in components]
    if len(set(ids)) != len(ids):
        raise ValidationFailure("A material appears twice in the recipe.", code="duplicate_component")
    if output_variant_id in ids:
        raise ValidationFailure("A product cannot be made from itself.", code="self_component")
    found = {v.pk for v in Variant.objects.unscoped().filter(pk__in=[output_variant_id, *ids], product__company_id=company.pk)}
    if output_variant_id not in found or set(ids) - found:
        raise ValidationFailure("Unknown product in the recipe.", code="unknown_variant")
    rows = []
    for i, c in enumerate(components, 1):
        q = qty(c.quantity, f"Material {i} quantity")
        try:
            scrap = Decimal(str(c.scrap_percent))
        except (InvalidOperation, ValueError):
            raise ValidationFailure(f"Material {i}: scrap must be a number.", code="bad_scrap") from None
        if not scrap.is_finite() or scrap < 0 or scrap >= 100:
            raise ValidationFailure(f"Material {i}: scrap must be from 0 up to (not including) 100 percent.", code="bad_scrap")
        rows.append((c.variant_id, q, scrap.quantize(FOUR, rounding=ROUND_HALF_UP)))
    return out_q, rows


def create_bom(*, actor, company: Company, code: str, name: str, output_variant_id: int, output_quantity, components: list[ComponentIn],
               requires_quality_check: bool = False) -> Bom:
    rbac.require_perm(actor, MANAGE, company.pk)
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code or not name:
        raise ValidationFailure("A recipe needs a code and a name.", code="name_required")
    out_q, rows = _check(company, output_variant_id, output_quantity, components)
    try:
        with transaction.atomic():
            bom = Bom.objects.unscoped().create(company=company, code=code, name=name, output_variant_id=output_variant_id, output_quantity=out_q,
                                                requires_quality_check=requires_quality_check)
            BomComponent.objects.unscoped().bulk_create([BomComponent(bom=bom, variant_id=v, quantity=q, scrap_percent=s) for v, q, s in rows])
            audit.record(action="manufacturing.bom.created", actor=actor, obj=bom, after={"code": code, "materials": len(rows)})
    except IntegrityError:
        raise Conflict("A recipe with that code already exists.", code="duplicate_code") from None
    return bom


def update_bom(*, actor, bom: Bom, name: str | None = None, output_quantity=None, components: list[ComponentIn] | None = None,
               requires_quality_check: bool | None = None, is_active: bool | None = None) -> Bom:
    """Changes apply to orders made afterwards; an order keeps the quantities it was made with."""
    rbac.require_perm(actor, MANAGE, bom.company_id)
    with transaction.atomic():
        bom = Bom.objects.unscoped().select_for_update().get(pk=bom.pk)
        before = audit.snapshot(bom)
        if name is not None:
            if not name.strip():
                raise ValidationFailure("A recipe needs a name.", code="name_required")
            bom.name = name.strip()
        if requires_quality_check is not None:
            bom.requires_quality_check = requires_quality_check
        if is_active is not None:
            bom.is_active = is_active
        if output_quantity is not None or components is not None:
            comps = components if components is not None else [ComponentIn(c.variant_id, c.quantity, c.scrap_percent) for c in BomComponent.objects.unscoped().filter(bom=bom)]
            out_q, rows = _check(bom.company, bom.output_variant_id, output_quantity if output_quantity is not None else bom.output_quantity, comps)
            bom.output_quantity = out_q
            if components is not None:
                BomComponent.objects.unscoped().filter(bom=bom).delete()
                BomComponent.objects.unscoped().bulk_create([BomComponent(bom=bom, variant_id=v, quantity=q, scrap_percent=s) for v, q, s in rows])
        bom.save()
        audit.record(action="manufacturing.bom.updated", actor=actor, obj=bom, before=before, after=audit.snapshot(bom))
    return bom
