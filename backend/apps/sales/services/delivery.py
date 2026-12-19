"""Delivery zones for the online shop: where we deliver and the fee, typed by the company."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.sales.models import DeliveryZone

MANAGE = "sales.delivery.manage"


def save_zone(*, actor, company: Company, name: str, fee, areas: str = "", is_active: bool = True, zone: DeliveryZone | None = None) -> DeliveryZone:
    rbac.require_perm(actor, MANAGE, company.pk)
    name = (name or "").strip()[:100]
    if not name:
        raise ValidationFailure("A zone needs a name.", code="name_required")
    try:
        f = Decimal(str(fee))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The fee must be a number.", code="bad_number") from None
    if not f.is_finite() or f < 0 or f != f.quantize(Decimal("0.0001")):
        raise ValidationFailure("The fee must be zero or more, with at most 4 decimals.", code="bad_number")
    if zone is None:
        if DeliveryZone.objects.unscoped().filter(company=company, name=name).exists():
            raise ValidationFailure("A zone with this name already exists.", code="duplicate_zone")
        zone = DeliveryZone.objects.unscoped().create(company=company, name=name, fee=f, areas=(areas or "")[:500], is_active=is_active)
        audit.record(action="sales.delivery_zone.created", actor=actor, obj=zone, after={"name": name, "fee": str(f)})
    else:
        before = {"name": zone.name, "fee": str(zone.fee), "active": zone.is_active}
        zone.name, zone.fee, zone.areas, zone.is_active = name, f, (areas or "")[:500], is_active
        zone.save()
        audit.record(action="sales.delivery_zone.updated", actor=actor, obj=zone, before=before, after={"name": name, "fee": str(f), "active": is_active})
    return zone


def active_zones(company_id: int) -> list[DeliveryZone]:
    return list(DeliveryZone.objects.unscoped().filter(company_id=company_id, is_active=True).order_by("name"))
