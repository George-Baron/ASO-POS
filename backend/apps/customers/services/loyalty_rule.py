"""The company's loyalty earning rule, and the two things that act on it: awarding points when a sale is recorded and
taking them back when that sale is voided. Sales announce both through events; this module never imports sales."""

from __future__ import annotations

import logging
from decimal import ROUND_FLOOR, Decimal, InvalidOperation

from django.db import transaction

from apps.core.exceptions import ValidationFailure
from apps.core.models import Company, User
from apps.core.services import audit, rbac
from apps.customers.models import Customer, LoyaltyEntry, LoyaltySettings
from apps.customers.services import loyalty

log = logging.getLogger(__name__)
MANAGE = "customers.loyalty.manage"
SALE_RECORDED = "sales.sale_recorded"  # event names are strings: the contract forbids importing sales
SALE_VOIDED = "sales.sale_voided"
POINTS_REDEEMED = "sales.points_redeemed"


def rule(company_id: int) -> dict:
    row = LoyaltySettings.objects.unscoped().filter(company_id=company_id).first()
    return {"earn_points": row.earn_points if row else 0, "per_amount": str(row.per_amount if row else Decimal(0))}


def points_for(total, earn_points: int, per_amount) -> int:
    """Whole points only: every full ``per_amount`` of the total earns ``earn_points``; a part-step earns nothing."""
    per = Decimal(str(per_amount))
    if not earn_points or per <= 0:
        return 0
    return int((Decimal(str(total)) / per).to_integral_value(rounding=ROUND_FLOOR)) * earn_points


def set_rule(*, actor, company: Company, earn_points, per_amount) -> dict:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    try:
        pts = int(earn_points)
        per = Decimal(str(per_amount))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationFailure("Points and amount must be numbers.", code="bad_rule") from None
    if isinstance(earn_points, float) or pts < 0 or pts > 1_000_000:
        raise ValidationFailure("Points must be a whole number, 0 or more.", code="bad_rule")
    if not per.is_finite() or per < 0 or per != per.quantize(Decimal("0.0001")):
        raise ValidationFailure("The amount must be 0 or more, with at most 4 decimals.", code="bad_rule")
    if pts > 0 and per <= 0:
        raise ValidationFailure("Say how much a customer spends to earn those points.", code="bad_rule")
    if pts == 0:
        per = Decimal(0)  # off means off: no stray amount left behind
    with transaction.atomic():
        row = LoyaltySettings.objects.unscoped().select_for_update().filter(company=company).first()
        before = rule(company.pk)
        if row is None:
            row = LoyaltySettings(company=company)
        row.earn_points, row.per_amount = pts, per
        row.save()
        audit.record(action="customers.loyalty.rule_set", actor=actor, obj=row, before=before, after=rule(company.pk))
    return rule(company.pk)


def _customer(payload) -> Customer | None:
    cid = payload.get("customer_id")
    if not cid:
        return None
    return Customer.objects.unscoped().filter(pk=cid, company_id=payload["company_id"], is_active=True).first()


def on_sale_recorded(payload: dict) -> None:
    """Award points for a sale. A problem here is logged and never stops the sale: the key makes a later retry safe."""
    try:
        customer = _customer(payload)
        if customer is None:
            return
        r = rule(customer.company_id)
        pts = points_for(payload["total"], r["earn_points"], r["per_amount"])
        if pts <= 0:
            return
        actor = User.objects.get(pk=payload["cashier_id"])
        with transaction.atomic():
            loyalty.post_points_system(actor=actor, customer=customer, points=pts, kind="earn", source_type="sale",
                                       source_id=str(payload["sale_id"]), memo=payload.get("receipt_no", ""))
    except Exception:  # noqa: BLE001
        log.exception("loyalty earn failed for sale %s", payload.get("sale_id"))


def on_points_redeemed(payload: dict) -> None:
    """Take the redeemed points off the customer's balance as a negative ledger entry (never a price edit). Unlike earning, a
    failure here stops the sale: points that are not there cannot be spent."""
    customer = _customer(payload)
    if customer is None:
        raise ValidationFailure("That customer is not active in this company.", code="unknown_customer")
    actor = User.objects.get(pk=payload["cashier_id"])
    loyalty.post_points_system(actor=actor, customer=customer, points=-int(payload["points"]), kind="redeem", source_type="sale_redeem",
                               source_id=str(payload["sale_id"]), memo=payload.get("receipt_no", ""))


def on_sale_voided(payload: dict) -> None:
    """A voided sale takes back what it earned (if it earned anything). Never blocks the void."""
    try:
        if not payload.get("customer_id"):
            return
        actor = User.objects.get(pk=payload["cashier_id"])
        for source_type, kind in (("sale", "earn"), ("sale_redeem", "redeem")):  # take back what it earned, give back what it spent
            entry = LoyaltyEntry.objects.unscoped().filter(company_id=payload["company_id"], source_type=source_type,
                                                          source_id=str(payload["sale_id"]), kind=kind).first()
            if entry is None:
                continue
            with transaction.atomic():
                loyalty.reverse_entry_system(actor=actor, entry=entry, reason=f"Sale voided ({payload.get('reference', '')})")
    except Exception:  # noqa: BLE001
        log.exception("loyalty reversal failed for sale %s", payload.get("sale_id"))


def till_download(company_id: int) -> dict:
    """What a till keeps so it can find a customer by phone with no connection."""
    rows = Customer.objects.unscoped().filter(company_id=company_id, is_active=True, phone_normalised__isnull=False).order_by("pk")
    return {"rule": rule(company_id), "customers": [{"id": c.pk, "name": c.name, "phone": c.phone_normalised} for c in rows[:20000]]}

