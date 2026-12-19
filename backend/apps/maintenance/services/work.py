"""Work orders and preventive schedules. Costs are recorded on the order; booking them is an ordinary expense in Finance."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.accounting.models import FixedAsset
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.maintenance.models import PreventiveSchedule, WorkOrder

ORDERS, SCHEDULES = "maintenance.workorder.manage", "maintenance.schedule.manage"


def _asset(company: Company, asset_id: int) -> FixedAsset:
    a = FixedAsset.objects.unscoped().filter(pk=asset_id, company=company).first()
    if a is None:
        raise ValidationFailure("Unknown asset.", code="unknown_asset")
    if a.status == "retired":
        raise Conflict("This asset is retired.", code="asset_retired")
    return a


def _money(v, label):
    try:
        d = Decimal(str(v or 0))
    except InvalidOperation:
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None
    if not d.is_finite() or d < 0:
        raise ValidationFailure(f"{label} cannot be negative.", code="bad_number")
    return d


def _new_order(*, actor, company, asset, description, kind, due_date=None, schedule=None, assigned_to="") -> WorkOrder:
    w = WorkOrder.objects.unscoped().create(company=company, asset=asset, schedule=schedule, kind=kind, description=description[:1000], due_date=due_date,
                                            assigned_to=assigned_to[:120], created_by=actor, reference=numbering.allocate(company=company, doc_type="work_order"))
    audit.record(action="maintenance.workorder.created", actor=actor, obj=w, extra={"asset": asset.code, "kind": kind})
    return w


def create_order(*, actor, company: Company, asset_id: int, description: str, due_date=None, assigned_to="") -> WorkOrder:
    rbac.require_perm(actor, ORDERS, company.pk)
    if not (description or "").strip():
        raise ValidationFailure("Say what needs doing.", code="description_required")
    with transaction.atomic():
        return _new_order(actor=actor, company=company, asset=_asset(company, asset_id), description=description.strip(), kind="corrective", due_date=due_date, assigned_to=assigned_to)


def _step(actor, order, to, allowed_from, reason, **fields):
    rbac.require_perm(actor, ORDERS, order.company_id)
    with transaction.atomic():
        w = WorkOrder.objects.unscoped().select_for_update().get(pk=order.pk)
        if w.status not in allowed_from:
            raise Conflict(f"A {w.status.replace('_', ' ')} work order cannot be moved to {to.replace('_', ' ')}.", code="bad_state")
        with status_change(actor, reason):
            w.status = to
            for k, v in fields.items():
                setattr(w, k, v)
            w.save()
        audit.record(action=f"maintenance.workorder.{to}", actor=actor, obj=w)
    return w


def start(*, actor, order: WorkOrder, assigned_to: str = "") -> WorkOrder:
    return _step(actor, order, "in_progress", {"open"}, "started", started_at=timezone.now(), assigned_to=assigned_to[:120] or order.assigned_to)


def cancel(*, actor, order: WorkOrder, reason: str) -> WorkOrder:
    if not (reason or "").strip():
        raise ValidationFailure("Say why it is cancelled.", code="reason_required")
    return _step(actor, order, "cancelled", {"open", "in_progress"}, reason)


def complete(*, actor, order: WorkOrder, outcome: str = "", labour_cost=0, parts_cost=0, downtime_hours=0, on: date | None = None) -> WorkOrder:
    on = on or timezone.localdate()
    w = _step(actor, order, "done", {"open", "in_progress"}, "completed", completed_on=on, outcome=outcome[:1000], labour_cost=_money(labour_cost, "Labour cost"),
              parts_cost=_money(parts_cost, "Parts cost"), downtime_hours=_money(downtime_hours, "Downtime"))
    if w.schedule_id:  # the next preventive job is due one interval after this one was done
        PreventiveSchedule.objects.unscoped().filter(pk=w.schedule_id).update(next_due=on + timedelta(days=PreventiveSchedule.objects.unscoped().get(pk=w.schedule_id).interval_days))
    return w


def create_schedule(*, actor, company: Company, asset_id: int, name: str, interval_days: int, first_due: date) -> PreventiveSchedule:
    rbac.require_perm(actor, SCHEDULES, company.pk)
    if not (name or "").strip() or int(interval_days) <= 0:
        raise ValidationFailure("A schedule needs a name and a number of days above zero.", code="bad_schedule")
    with transaction.atomic():
        s = PreventiveSchedule.objects.unscoped().create(company=company, asset=_asset(company, asset_id), name=name.strip()[:200], interval_days=int(interval_days),
                                                          next_due=first_due, created_by=actor)
        audit.record(action="maintenance.schedule.created", actor=actor, obj=s)
    return s


def generate_due(*, actor, company: Company, today: date | None = None) -> list[WorkOrder]:
    """One preventive work order for every active schedule that is due and has none open. Running it twice makes no extra orders."""
    rbac.require_perm(actor, SCHEDULES, company.pk)
    today = today or timezone.localdate()
    made = []
    with transaction.atomic():
        for s in PreventiveSchedule.objects.unscoped().select_for_update().filter(company=company, is_active=True, next_due__lte=today).select_related("asset"):
            if s.asset.status == "retired" or WorkOrder.objects.unscoped().filter(schedule=s, status__in=["open", "in_progress"]).exists():
                continue
            made.append(_new_order(actor=actor, company=company, asset=s.asset, description=s.name, kind="preventive", due_date=s.next_due, schedule=s))
    return made
