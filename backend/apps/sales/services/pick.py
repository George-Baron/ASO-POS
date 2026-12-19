"""Pick, pack and dispatch the goods of a customer order or a paid online order.

open -> picked -> packed -> dispatched (or cancelled). A pick list moves no stock and posts nothing. It lists what is left to
send (order quantity minus what earlier dispatched lists carried), suggests the bins that hold it, records what was really
picked (a short pick needs a reason) and, when everything on the order has gone out, closes the order: a customer order
becomes fulfilled, an online order becomes dispatched. A partly sent order stays open and can have another list for the rest.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.models import StockQuant
from apps.sales.models import PickList, PickListLine, SalesOrder, SalesOrderLine, WebOrder, WebOrderLine
from apps.sales.services import quotes, web

MANAGE = "sales.pick.manage"
DELIVER = "sales.pick.deliver"
ACTIVE_STATES = ["open", "picked", "packed"]
ZERO = Decimal(0)
FOUR = Decimal("0.0001")


@dataclass(frozen=True)
class PickIn:
    line_no: int
    picked: Decimal | str
    short_reason: str = ""


def _dec(value) -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The picked quantity must be a number.", code="bad_quantity") from None
    if not d.is_finite() or d < 0 or d != d.quantize(FOUR):
        raise ValidationFailure("The picked quantity must be zero or more, with at most 4 decimals.", code="bad_quantity")
    return d


def _order_lines(order=None, web_order=None) -> dict[int, tuple[str, str, Decimal]]:
    rows = SalesOrderLine.objects.unscoped().filter(order=order) if order is not None else WebOrderLine.objects.unscoped().filter(order=web_order)
    out: dict[int, list] = {}
    for r in rows.order_by("line_no"):
        cur = out.setdefault(r.variant_id, [r.sku, r.name, ZERO])
        cur[2] += r.quantity
    return {k: (v[0], v[1], v[2]) for k, v in out.items()}


def remaining(*, order=None, web_order=None) -> dict[int, Decimal]:
    """Quantity of each variant still to send: ordered, less what dispatched lists carried."""
    sent: dict[int, Decimal] = defaultdict(lambda: ZERO)
    qs = PickListLine.objects.unscoped().filter(pick_list__status="dispatched")
    qs = qs.filter(pick_list__order=order) if order is not None else qs.filter(pick_list__web_order=web_order)
    for r in qs.values("variant_id").annotate(q=Sum("picked")):
        sent[r["variant_id"]] = r["q"] or ZERO
    return {vid: left for vid, (_s, _n, q) in _order_lines(order, web_order).items() if (left := q - sent[vid]) > 0}


def bins_for(branch_id: int, variant_ids) -> dict[int, list[dict]]:
    """Where the stock of each variant sits in the branch, biggest holding first."""
    rows = (StockQuant.objects.unscoped().filter(branch_id=branch_id, variant_id__in=list(variant_ids), quantity__gt=0)
            .values("variant_id", "location_id", "location__code").annotate(q=Sum("quantity")).order_by("-q", "location__code"))
    out: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        out[r["variant_id"]].append({"location": r["location__code"], "quantity": str(r["q"])})
    return out


def create_pick_list(*, actor, client_key: str, order: SalesOrder | None = None, web_order: WebOrder | None = None) -> tuple[PickList, bool]:
    if (order is None) == (web_order is None):
        raise ValidationFailure("Pick for one order at a time.", code="one_order")
    src = order or web_order
    rbac.require_perm(actor, MANAGE, src.company_id, src.branch_id)
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if (ex := PickList.objects.unscoped().filter(company_id=src.company_id, client_key=key).first()) is not None:
        if ex.order_id != (order.pk if order else None) or ex.web_order_id != (web_order.pk if web_order else None):
            raise Conflict("That client key was already used for a different pick list.", code="key_reused")
        return ex, False
    try:
        with transaction.atomic():
            if order is not None:
                o = SalesOrder.objects.unscoped().select_for_update().get(pk=order.pk)
                if o.status != "open":
                    raise Conflict(f"A {o.status} order cannot be picked.", code="order_not_open")
            else:
                w = WebOrder.objects.unscoped().select_for_update().get(pk=web_order.pk)
                if w.status != WebOrder.PAID or w.sale_id is None:
                    raise Conflict("Only a paid order that has been posted to the books can be picked.", code="order_not_ready")
            left = remaining(order=order, web_order=web_order)
            if not left:
                raise Conflict("Everything on this order has already been sent.", code="nothing_to_pick")
            if PickList.objects.unscoped().filter(**({"order": order} if order else {"web_order": web_order}), status__in=["open", "picked", "packed"]).exists():
                raise Conflict("This order already has a pick list in progress.", code="pick_list_active")
            lines = _order_lines(order, web_order)
            pl = PickList.objects.unscoped().create(
                company_id=src.company_id, branch_id=src.branch_id, client_key=key, order=order, web_order=web_order, created_by=actor,
                reference=numbering.allocate(company=src.company, doc_type="pick_list", branch=src.branch))
            PickListLine.objects.unscoped().bulk_create([
                PickListLine(pick_list=pl, line_no=i, variant_id=vid, sku=lines[vid][0], name=lines[vid][1], quantity=q) for i, (vid, q) in enumerate(left.items(), 1)])
            audit.record(action="sales.pick_list.created", actor=actor, obj=pl, after={"reference": pl.reference, "order": (order or web_order).reference, "lines": len(left)})
    except IntegrityError:
        if (ex := PickList.objects.unscoped().filter(company_id=src.company_id, client_key=key).first()) is not None:
            return ex, False
        raise Conflict("This order already has a pick list in progress.", code="pick_list_active") from None
    return pl, True


def _locked(pl: PickList, *allowed: str) -> PickList:
    p = PickList.objects.unscoped().select_for_update().get(pk=pl.pk)
    if p.status not in allowed:
        raise Conflict(f"A pick list that is {p.status} cannot do that.", code="bad_transition")
    return p


def record_picks(*, actor, pick_list: PickList, entries: list[PickIn]) -> PickList:
    rbac.require_perm(actor, MANAGE, pick_list.company_id, pick_list.branch_id)
    if not entries:
        raise ValidationFailure("Nothing to record.", code="no_entries")
    with transaction.atomic():
        p = _locked(pick_list, "open")
        lines = {x.line_no: x for x in PickListLine.objects.unscoped().filter(pick_list=p)}
        for e in entries:
            ln = lines.get(e.line_no)
            if ln is None:
                raise ValidationFailure(f"There is no line {e.line_no} on this list.", code="unknown_line")
            qty, reason = _dec(e.picked), (e.short_reason or "").strip()[:300]
            if qty > ln.quantity:
                raise ValidationFailure(f"{ln.sku}: only {ln.quantity:f} is wanted.", code="over_pick")
            if qty < ln.quantity and not reason:
                raise ValidationFailure(f"{ln.sku}: say why less than {ln.quantity:f} was picked.", code="short_reason_required")
            ln.picked, ln.short_reason = qty, reason if qty < ln.quantity else ""
            ln.save(update_fields=["picked", "short_reason"])
    return p


def confirm_picked(*, actor, pick_list: PickList) -> PickList:
    rbac.require_perm(actor, MANAGE, pick_list.company_id, pick_list.branch_id)
    with transaction.atomic():
        p = _locked(pick_list, "open")
        lines = list(PickListLine.objects.unscoped().filter(pick_list=p))
        if any(x.picked is None for x in lines):
            raise ValidationFailure("Record the picked quantity of every line first (0 if none was found).", code="unpicked_lines")
        if all(x.picked == 0 for x in lines):
            raise ValidationFailure("Nothing was picked. Cancel the list instead.", code="nothing_picked")
        p.status = "picked"
        with status_change(actor, 'all lines picked'):
            p.save(update_fields=["status"])
        audit.record(action="sales.pick_list.picked", actor=actor, obj=p)
    return p


def pack(*, actor, pick_list: PickList, packages, note: str = "") -> PickList:
    rbac.require_perm(actor, MANAGE, pick_list.company_id, pick_list.branch_id)
    try:
        n = int(str(packages).strip())
    except ValueError:
        n = 0
    if n < 1 or n > 999:
        raise ValidationFailure("Enter how many packages (1 or more).", code="bad_packages")
    with transaction.atomic():
        p = _locked(pick_list, "picked")
        p.status, p.packages, p.pack_note = "packed", n, (note or "").strip()[:300]
        p.save(update_fields=["status", "packages", "pack_note"])
        audit.record(action="sales.pick_list.packed", actor=actor, obj=p, extra={"packages": n})
    return p


def dispatch(*, actor, pick_list: PickList, carrier: str, waybill: str = "") -> PickList:
    """Send the packed goods out. When nothing is left on the order, the order is closed too (needs that order's own permission)."""
    rbac.require_perm(actor, MANAGE, pick_list.company_id, pick_list.branch_id)
    carrier, waybill = (carrier or "").strip()[:100], (waybill or "").strip()[:100]
    if not carrier:
        raise ValidationFailure("Enter who is carrying the goods (carrier, driver or 'collected').", code="carrier_required")
    with transaction.atomic():
        p = _locked(pick_list, "packed")
        p.status, p.carrier, p.waybill, p.dispatched_at = "dispatched", carrier, waybill, timezone.now()
        p.save(update_fields=["status", "carrier", "waybill", "dispatched_at"])
        left = remaining(order=p.order, web_order=p.web_order)
        closed = False
        if not left:
            closed = True
            if p.order_id:
                quotes.fulfil_order(actor=actor, order=p.order, note=f"Dispatched on {p.reference}")
            else:
                web.dispatch_order(actor=actor, order=p.web_order)
        audit.record(action="sales.pick_list.dispatched", actor=actor, obj=p, extra={"carrier": carrier, "waybill": waybill, "order_closed": closed, "still_to_send": len(left)})
    return p


def deliver(*, actor, pick_list: PickList, received_by: str, note: str = "", delivered_at=None) -> PickList:
    """The driver hands the goods over. Needs who received them. Sending the same confirmation again (a phone that was offline and retried)
    changes nothing. A web order moves to delivered once its last pick list is delivered."""
    rbac.require_perm(actor, DELIVER, pick_list.company_id, pick_list.branch_id)
    who = (received_by or "").strip()[:200]
    if not who:
        raise ValidationFailure("Enter who received the goods.", code="receiver_required")
    with transaction.atomic():
        p = PickList.objects.unscoped().select_for_update().get(pk=pick_list.pk)
        if p.status == "delivered":
            return p
        if p.status != "dispatched":
            raise Conflict(f"A pick list that is {p.status} cannot be delivered.", code="bad_transition")
        p.status, p.delivered_at, p.delivered_by, p.delivered_to, p.delivery_note = "delivered", delivered_at or timezone.now(), actor, who, (note or "").strip()[:500]
        with status_change(actor, f"delivered to {who}"):
            p.save(update_fields=["status", "delivered_at", "delivered_by", "delivered_to", "delivery_note"])
        if p.web_order_id and not PickList.objects.unscoped().filter(web_order_id=p.web_order_id, status__in=[*ACTIVE_STATES, "dispatched"]).exists():
            wo = WebOrder.objects.unscoped().get(pk=p.web_order_id)
            if wo.status == WebOrder.DISPATCHED:
                web.deliver_order(actor=actor, order=wo)
        audit.record(action="sales.pick_list.delivered", actor=actor, obj=p, extra={"received_by": who})
    return p


def cancel(*, actor, pick_list: PickList, reason: str) -> PickList:
    rbac.require_perm(actor, MANAGE, pick_list.company_id, pick_list.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to cancel a pick list.", code="reason_required")
    with transaction.atomic():
        p = _locked(pick_list, "open", "picked", "packed")
        p.status, p.closing_note = "cancelled", reason
        p.save(update_fields=["status", "closing_note"])
        audit.record(action="sales.pick_list.cancelled", actor=actor, obj=p, extra={"reason": reason})
    return p


__all__ = ["PickIn", "bins_for", "cancel", "confirm_picked", "create_pick_list", "deliver", "dispatch", "pack", "record_picks", "remaining"]
