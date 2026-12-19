"""Work centres, routes and the labour-and-machine cost a route implies. The rates are the company's own; none is built in."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.manufacturing.models import Bom, RouteStep, WorkCentre

MANAGE = "manufacturing.route.manage"
FOUR = Decimal("0.0001")


def _dec(v, label, *, positive=False):
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None
    if not d.is_finite() or d < 0 or (positive and d == 0):
        raise ValidationFailure(f"{label} must be {'above zero' if positive else 'zero or more'}.", code="bad_number")
    return d


def save_work_centre(*, actor, company: Company, code: str, name: str, hourly_rate, hours_per_day="8", centre: WorkCentre | None = None, is_active=True) -> WorkCentre:
    rbac.require_perm(actor, MANAGE, company.pk)
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code or not name:
        raise ValidationFailure("A work centre needs a code and a name.", code="name_required")
    rate, hours = _dec(hourly_rate, "Hourly rate"), _dec(hours_per_day, "Hours per day", positive=True)
    try:
        with transaction.atomic():
            if centre is None:
                centre = WorkCentre.objects.unscoped().create(company=company, code=code, name=name, hourly_rate=rate, hours_per_day=hours)
                audit.record(action="manufacturing.workcentre.created", actor=actor, obj=centre)
            else:
                before = audit.snapshot(centre)
                centre.name, centre.hourly_rate, centre.hours_per_day, centre.is_active = name, rate, hours, is_active
                centre.save()
                audit.record(action="manufacturing.workcentre.updated", actor=actor, obj=centre, before=before, after=audit.snapshot(centre))
    except IntegrityError:
        raise Conflict("A work centre with that code already exists.", code="duplicate_code") from None
    return centre


@dataclass(frozen=True)
class StepIn:
    name: str
    work_centre_id: int
    setup_minutes: Decimal | str = 0
    run_minutes_per_unit: Decimal | str = 0


def set_route(*, actor, bom: Bom, steps: list[StepIn]) -> list[RouteStep]:
    """Replace the route of the current version of a recipe. Steps are numbered in the order given."""
    rbac.require_perm(actor, MANAGE, bom.company_id)
    with transaction.atomic():
        b = Bom.objects.unscoped().select_for_update().get(pk=bom.pk)
        if not b.is_active:
            raise Conflict("Only the current version of a recipe can have its route changed.", code="not_current_version")
        centres = {c.pk: c for c in WorkCentre.objects.unscoped().filter(company_id=b.company_id, pk__in=[s.work_centre_id for s in steps], is_active=True)}
        rows = []
        for i, s in enumerate(steps, 1):
            if s.work_centre_id not in centres or not (s.name or "").strip():
                raise ValidationFailure(f"Step {i} needs a name and an active work centre.", code="bad_step")
            rows.append(RouteStep(bom=b, sequence=i, name=s.name.strip()[:120], work_centre_id=s.work_centre_id, setup_minutes=_dec(s.setup_minutes, f"Step {i} setup"),
                                  run_minutes_per_unit=_dec(s.run_minutes_per_unit, f"Step {i} run time")))
        RouteStep.objects.unscoped().filter(bom=b).delete()
        RouteStep.objects.unscoped().bulk_create(rows)
        audit.record(action="manufacturing.route.set", actor=actor, obj=b, extra={"steps": len(rows)})
    return rows


def planned_conversion_cost(bom: Bom, quantity) -> dict:
    """Labour and machine cost for making `quantity`: per step (setup + run x quantity) minutes at the centre's hourly rate."""
    q = _dec(quantity, "Quantity", positive=True)
    lines, total = [], Decimal(0)
    for r in RouteStep.objects.unscoped().filter(bom=bom).select_related("work_centre").order_by("sequence"):
        minutes = r.setup_minutes + r.run_minutes_per_unit * q
        cost = (minutes / 60 * r.work_centre.hourly_rate).quantize(FOUR, rounding=ROUND_HALF_UP)
        total += cost
        lines.append({"sequence": r.sequence, "name": r.name, "work_centre": r.work_centre.code, "minutes": f"{minutes:f}", "hours": f"{(minutes / 60):.4f}", "cost": f"{cost:f}"})
    return {"bom": bom.pk, "quantity": f"{q:f}", "steps": lines, "conversion_cost": f"{total:f}", "total_hours": f"{sum((Decimal(x['hours']) for x in lines), Decimal(0)):f}"}
