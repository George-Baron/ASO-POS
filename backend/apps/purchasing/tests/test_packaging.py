"""Buying by pack (doc 28): orders and receipts in cartons, stock and cost per piece, over-receipt in base units."""

from decimal import Decimal

import pytest

from apps.catalog.services import packaging as pk
from apps.core.exceptions import ValidationFailure
from apps.inventory.models import StockLayer, StockQuant
from apps.purchasing.models import GoodsReceiptLine, PurchaseOrderLine
from apps.purchasing.services import orders, receiving
from apps.purchasing.tests.conftest import *  # noqa: F401,F403
from apps.purchasing.tests.conftest import ORDER_DATE, approve_po
from apps.purchasing.tests.test_receiving import grn

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def carton(boss, v1):
    return pk.create_packaging(actor=boss, variant=v1, name="Carton", code="CTN", factor=12)


@pytest.fixture
def po_cartons(company, branch_a, boss, manager, supplier, policy, v1, carton):  # noqa: F811
    o = orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(10), D(120), carton.pk)])  # 10 cartons at 120 each
    return approve_po(o, boss, manager)


def on_hand(v):
    return sum(q.quantity for q in StockQuant.objects.unscoped().filter(variant=v))


def test_an_order_in_cartons_keeps_the_packs_typed_and_the_base_units_the_ledger_uses(po_cartons, v1, carton):
    ln = PurchaseOrderLine.objects.unscoped().get(order=po_cartons)
    assert (ln.quantity, ln.unit_cost) == (D(120), D(10))  # 120 pieces at 10 each
    assert (ln.packaging_name, ln.factor, ln.pack_quantity, ln.pack_unit_cost) == ("Carton", D(12), D(10), D(120))
    assert po_cartons.total_value == D(1200)  # 10 x 120, from what was typed


def test_receiving_cartons_puts_pieces_in_at_the_per_piece_cost_and_sells_as_pieces(
        po_cartons, boss, accounts, loc_a1, v1, carton):  # noqa: F811
    gr = grn(boss, po_cartons, loc_a1, [receiving.ReceiptLineIn(v1.pk, D(4), D(120), packaging_id=carton.pk)])
    assert on_hand(v1) == 48
    assert StockLayer.objects.unscoped().get(variant=v1).unit_cost == D(10)
    rl = GoodsReceiptLine.objects.unscoped().get(receipt=gr)
    assert (rl.quantity, rl.unit_cost, rl.pack_quantity, rl.pack_unit_cost, rl.packaging_name) == (D(48), D(10), D(4), D(120), "Carton")
    assert gr.total_value == D(480)
    po_line = PurchaseOrderLine.objects.unscoped().get(order=po_cartons)
    assert po_line.received_quantity == 48


def test_cost_defaults_to_the_orders_and_may_receive_loose_pieces_against_a_carton_order(po_cartons, boss, accounts, loc_a1, v1, carton):
    grn(boss, po_cartons, loc_a1, [receiving.ReceiptLineIn(v1.pk, D(1), packaging_id=carton.pk)], key="a")
    grn(boss, po_cartons, loc_a1, [receiving.ReceiptLineIn(v1.pk, D(6))], key="b")  # six pieces, base unit
    assert on_hand(v1) == 18
    rls = list(GoodsReceiptLine.objects.unscoped().order_by("id"))
    assert (rls[0].pack_unit_cost, rls[0].unit_cost) == (D(120), D(10))
    assert (rls[1].packaging_id, rls[1].pack_quantity, rls[1].factor) == (None, None, D(1))


def test_over_receipt_is_judged_in_base_units_across_packs_and_pieces(po_cartons, boss, accounts, loc_a1, v1, carton):
    grn(boss, po_cartons, loc_a1, [receiving.ReceiptLineIn(v1.pk, D(9), D(120), packaging_id=carton.pk)], key="a")  # 108 of 120
    with pytest.raises(ValidationFailure) as e:
        grn(boss, po_cartons, loc_a1, [receiving.ReceiptLineIn(v1.pk, D(2), D(120), packaging_id=carton.pk)], key="b")  # 24 more
    assert e.value.code == "over_receipt"
    grn(boss, po_cartons, loc_a1, [receiving.ReceiptLineIn(v1.pk, D(12))], key="c")  # exactly the last 12 pieces
    assert on_hand(v1) == 120


def test_a_replayed_carton_receipt_adds_nothing(po_cartons, boss, accounts, loc_a1, v1, carton):
    line = [receiving.ReceiptLineIn(v1.pk, D(1), D(120), packaging_id=carton.pk)]
    a = grn(boss, po_cartons, loc_a1, line, key="same")
    b = grn(boss, po_cartons, loc_a1, line, key="same")
    assert a.pk == b.pk and on_hand(v1) == 12


def test_a_pack_not_bought_or_of_another_product_is_refused(company, branch_a, boss, supplier, policy, v1, v2):
    sales_only = pk.create_packaging(actor=boss, variant=v1, name="Display", code="DSP", factor=6, purchase_allowed=False)
    other = pk.create_packaging(actor=boss, variant=v2, name="Box", code="BX", factor=4)
    for pack, code in ((sales_only, "packaging_not_for_purchase"), (other, "unknown_packaging")):
        with pytest.raises(ValidationFailure) as e:
            orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                                lines=[orders.OrderLineIn(v1.pk, D(1), D(1), pack.pk)])
        assert e.value.code == code


def test_a_factor_edit_after_ordering_does_not_change_the_order_or_the_receipt_already_made(po_cartons, boss, accounts, loc_a1, v1, carton):
    grn(boss, po_cartons, loc_a1, [receiving.ReceiptLineIn(v1.pk, D(1), D(120), packaging_id=carton.pk)], key="a")
    pk.update_packaging(actor=boss, packaging=carton, factor=24, reason="supplier changed the carton")
    assert PurchaseOrderLine.objects.unscoped().get(order=po_cartons).quantity == 120
    assert GoodsReceiptLine.objects.unscoped().get().quantity == 12
