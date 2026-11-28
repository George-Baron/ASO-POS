# ruff: noqa: F811
"""Stock sent between branches: ship into transit, receive into bins, partial receipts, cost carried across, permissions per branch."""

from decimal import Decimal

import pytest

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import Role, StockLocation
from apps.inventory.models import StockLayer, StockQuant
from apps.inventory.services import ledger
from apps.inventory.services import warehouse as wh
from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db
D = Decimal


def qty(variant, loc):
    q = StockQuant.objects.unscoped().filter(variant=variant, location=loc).first()
    return q.quantity if q else D(0)


@pytest.fixture
def stock(move, v1, v2, loc_a1):
    receive(move, v1, loc_a1, 10, 6)
    receive(move, v2, loc_a1, 4, 3)


@pytest.fixture
def transit_b(company, branch_b, wh_b):
    return StockLocation.objects.unscoped().create(company=company, branch=branch_b, warehouse=wh_b, code="TRANSIT", name="In transit", kind="transit")


def ship(boss, company, branch_a, branch_b, transit_b, lines, key="s1", **kw):
    return wh.ship_transfer(actor=boss, company=company, from_branch=branch_a, to_branch=branch_b, transit_location=transit_b, client_key=key, lines=lines, **kw)


def sl(v, loc, q="1"):
    return wh.ShipLineIn(v.pk, loc.pk, q)


def test_shipping_takes_stock_out_of_the_sender_and_holds_it_in_transit_at_cost(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, stock):
    bt, created = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "4")])
    assert created and bt.reference.startswith("BTR/") and bt.status == "in_transit"
    assert (qty(v1, loc_a1), qty(v1, transit_b)) == (D(6), D(4))
    assert ledger.stock_value(branch_a.pk, v1.pk) == D(36) and ledger.stock_value(branch_b.pk, v1.pk) == D(24)  # the cost travels with the goods
    assert {x.unit_cost for x in StockLayer.objects.unscoped().filter(branch=branch_b, variant=v1)} == {D(6)}
    assert ledger.verify_projection() == []


def test_receiving_books_the_stock_into_bins_and_completes_the_transfer(boss, company, branch_a, branch_b, transit_b, v1, v2, loc_a1, loc_b1, stock):
    bt, _ = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "4"), sl(v2, loc_a1, "2")])
    bt, created = wh.receive_transfer(actor=boss, transfer=bt, client_key="r1", entries=[wh.ReceiveIn(1, "4", loc_b1.pk), wh.ReceiveIn(2, "2", loc_b1.pk)])
    assert created and bt.status == "received" and bt.received_at
    assert (qty(v1, loc_b1), qty(v1, transit_b), qty(v2, loc_b1), qty(v2, transit_b)) == (D(4), D(0), D(2), D(0))
    assert ledger.stock_value(branch_b.pk) == D(4 * 6 + 2 * 3)
    assert ledger.verify_projection() == []


def test_a_partial_receipt_keeps_the_transfer_open_and_over_receiving_is_refused(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, loc_b1, stock):
    bt, _ = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "4")])
    bt, _ = wh.receive_transfer(actor=boss, transfer=bt, client_key="r1", entries=[wh.ReceiveIn(1, "3", loc_b1.pk)])
    assert bt.status == "in_transit" and qty(v1, transit_b) == D(1)
    with pytest.raises(ValidationFailure) as e:
        wh.receive_transfer(actor=boss, transfer=bt, client_key="r2", entries=[wh.ReceiveIn(1, "2", loc_b1.pk)])
    assert e.value.code == "over_receipt"
    bt, _ = wh.receive_transfer(actor=boss, transfer=bt, client_key="r3", entries=[wh.ReceiveIn(1, "1", loc_b1.pk)])
    assert bt.status == "received"
    with pytest.raises(Conflict) as e:
        wh.receive_transfer(actor=boss, transfer=bt, client_key="r4", entries=[wh.ReceiveIn(1, "1", loc_b1.pk)])
    assert e.value.code == "already_received"


def test_sending_the_same_receiving_round_again_changes_nothing(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, loc_b1, stock):
    bt, _ = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "4")])
    wh.receive_transfer(actor=boss, transfer=bt, client_key="r1", entries=[wh.ReceiveIn(1, "2", loc_b1.pk)])
    _, created = wh.receive_transfer(actor=boss, transfer=bt, client_key="r1", entries=[wh.ReceiveIn(1, "2", loc_b1.pk)])
    assert not created and qty(v1, loc_b1) == D(2)


def test_shipping_replays_by_key_and_refuses_a_different_cart(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, stock):
    a, c1 = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "2")])
    b, c2 = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "2")])
    assert c1 and not c2 and a.pk == b.pk and qty(v1, transit_b) == D(2)
    with pytest.raises(Conflict) as e:
        ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "3")])
    assert e.value.code == "key_reused"


def test_cannot_send_more_than_the_bin_holds(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, stock):
    with pytest.raises(Conflict) as e:
        ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "11")])
    assert e.value.code == "insufficient_stock" and qty(v1, loc_a1) == D(10)


def test_bad_shipments_are_refused(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, loc_b1, stock):
    with pytest.raises(ValidationFailure) as e:
        ship(boss, company, branch_a, branch_a, transit_b, [sl(v1, loc_a1)], key="a")
    assert e.value.code == "same_branch"
    with pytest.raises(ValidationFailure) as e:
        ship(boss, company, branch_a, branch_b, loc_b1, [sl(v1, loc_a1)], key="b")  # an ordinary bin is not a transit location
    assert e.value.code == "bad_transit_location"
    for q in ("0", "-1", "abc"):
        with pytest.raises(ValidationFailure) as e:
            ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, q)], key="c" + q)
        assert e.value.code == "bad_quantity"
    with pytest.raises(ValidationFailure) as e:
        ship(boss, company, branch_a, branch_b, transit_b, [], key="d")
    assert e.value.code == "no_lines"


def test_receiving_must_go_into_a_bin_of_the_receiving_branch(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, loc_a2, stock):
    bt, _ = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "2")])
    for loc in (loc_a2, transit_b):
        with pytest.raises(ValidationFailure) as e:
            wh.receive_transfer(actor=boss, transfer=bt, client_key="x" + loc.code, entries=[wh.ReceiveIn(1, "1", loc.pk)])
        assert e.value.code == "bad_location"


def test_closing_short_needs_a_reason_and_leaves_the_missing_stock_visible_in_transit(boss, company, branch_a, branch_b, transit_b, v1, loc_a1, loc_b1, stock):
    bt, _ = ship(boss, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "4")])
    wh.receive_transfer(actor=boss, transfer=bt, client_key="r1", entries=[wh.ReceiveIn(1, "3", loc_b1.pk)])
    with pytest.raises(ValidationFailure):
        wh.close_short(actor=boss, transfer=bt, reason=" ")
    bt = wh.close_short(actor=boss, transfer=bt, reason="One carton lost on the road")
    assert bt.status == "received" and "lost on the road" in bt.closing_note and qty(v1, transit_b) == D(1)


def test_each_end_needs_its_own_permission(make_user, grant, roles, company, branch_a, branch_b, transit_b, v1, loc_a1, loc_b1, stock):
    shipper_role = Role.objects.create(name="Shipper", permissions=["inventory.branchtransfer.ship", "inventory.stock.post"])
    receiver_role = Role.objects.create(name="Receiver", permissions=["inventory.branchtransfer.receive", "inventory.stock.post", "inventory.branchtransfer.view"])
    sender, receiver = make_user("s@x.com"), make_user("r@x.com")
    grant(sender, shipper_role, company, branch_a)
    grant(receiver, receiver_role, company, branch_b)
    with pytest.raises(PermissionFailure):
        ship(receiver, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1)], key="nope")  # the receiver cannot ship from A
    bt, _ = ship(sender, company, branch_a, branch_b, transit_b, [sl(v1, loc_a1, "2")])
    with pytest.raises(PermissionFailure):
        wh.receive_transfer(actor=sender, transfer=bt, client_key="r1", entries=[wh.ReceiveIn(1, "1", loc_b1.pk)])  # the sender cannot receive at B
    bt, _ = wh.receive_transfer(actor=receiver, transfer=bt, client_key="r1", entries=[wh.ReceiveIn(1, "2", loc_b1.pk)])
    assert bt.status == "received"
