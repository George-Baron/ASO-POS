"""Cost uplift of received stock (landed cost). Only this module changes the cost of an existing FIFO layer.

A layer is the stock one receipt line brought in. A late freight or duty charge raises the cost of the units still on
hand; the share belonging to units already issued can no longer be added to stock, so it is returned as "expensed" for
the caller to book to cost of sales. Quantities never change here.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from apps.core.exceptions import Conflict
from apps.inventory.models import StockLayer

FOUR = Decimal("0.0001")
ZERO = Decimal(0)


@dataclass(frozen=True)
class Uplift:
    layer_id: int
    old_unit_cost: Decimal
    new_unit_cost: Decimal
    remaining: Decimal
    inventory_value: Decimal  # added to the value of stock on hand
    expensed_value: Decimal  # belongs to units already issued


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def uplift_layers(*, company_id: int, receipt_id: int, variant_id: int, batch_id: int | None, amount: Decimal) -> list[Uplift]:
    """Spread ``amount`` over the layers one goods receipt created for a variant (and batch), in proportion to quantity received."""
    with transaction.atomic():
        layers = list(StockLayer.objects.unscoped().select_for_update().filter(
            company_id=company_id, variant_id=variant_id, is_debt=False, source_line__move__source_type="goods_receipt",
            source_line__move__source_id=str(receipt_id), source_line__batch_id=batch_id).order_by("id"))
        total_in = sum((x.quantity_in for x in layers), ZERO)
        if not layers or total_in <= 0:
            raise Conflict("The stock from this receipt could not be found.", code="layer_missing")
        out, given = [], ZERO
        for i, ly in enumerate(layers):
            share = _q(amount - given) if i == len(layers) - 1 else _q(amount * ly.quantity_in / total_in)
            given += share
            if ly.remaining > 0:
                inv_part = share * ly.remaining / ly.quantity_in
                new_cost = _q(ly.unit_cost + inv_part / ly.remaining)
                inv_value = _q((new_cost - ly.unit_cost) * ly.remaining)
            else:
                new_cost, inv_value = ly.unit_cost, ZERO
            out.append(Uplift(ly.pk, ly.unit_cost, new_cost, ly.remaining, inv_value, share - inv_value))
            if new_cost != ly.unit_cost:
                StockLayer.objects.unscoped().filter(pk=ly.pk).update(unit_cost=new_cost)
        return out


def restore_layer(*, layer_id: int, old_unit_cost: Decimal, new_unit_cost: Decimal, remaining_at_post: Decimal) -> None:
    """Undo an uplift. Refused once any of that stock has left, because the cost the sale used can no longer be corrected."""
    ly = StockLayer.objects.unscoped().select_for_update().get(pk=layer_id)
    if ly.remaining != remaining_at_post or ly.unit_cost != new_unit_cost:
        raise Conflict("Some of that stock has been sold or moved since the landed cost was added, so it can no longer be reversed.", code="stock_moved_since")
    if new_unit_cost != old_unit_cost:
        StockLayer.objects.unscoped().filter(pk=layer_id).update(unit_cost=old_unit_cost)
