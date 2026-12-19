# ruff: noqa: F811
"""Pick, pack and dispatch: remaining quantities, short picks, one list per order, order closing, partial dispatch."""

from decimal import Decimal

import pytest

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.inventory.tests.test_pricing import levels, live, manager, policy  # noqa: F401
from apps.sales.models import PickList, WebOrder
from apps.sales.services import pick as svc
from apps.sales.services import quotes
from apps.sales.tests.conftest import accounts, stocked  # noqa: F401
from apps.sales.tests.test_web import calls, pay, shop, sk  # noqa: F401
from apps.sales.tests.test_web import order as web_order

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def cust_order(boss, company, branch_a, v1, v2):
    return quotes.create_order(actor=boss, company=company, branch=branch_a, client_key="o1", customer_name="Ada Stores",
                               lines=[quotes.DocLineIn(v1.pk, D(5), D(10), D(0)), quotes.DocLineIn(v2.pk, D(2), D(20), D(0))])[0]


def new(boss, order=None, web=None, key="p1"):
    return svc.create_pick_list(actor=boss, client_key=key, order=order, web_order=web)


def pick_all(boss, pl, short=None):
    lines = list(pl.lines.all()) if False else None  # noqa: F841
    from apps.sales.models import PickListLine
    rows = PickListLine.objects.unscoped().filter(pick_list=pl).order_by("line_no")
    entries = []
    for ln in rows:
        want = (short or {}).get(ln.sku)
        entries.append(svc.PickIn(ln.line_no, want[0] if want else ln.quantity, want[1] if want else ""))
    svc.record_picks(actor=boss, pick_list=pl, entries=entries)
    return svc.confirm_picked(actor=boss, pick_list=pl)


def lines(pl):
    from apps.sales.models import PickListLine
    return {x.sku: x for x in PickListLine.objects.unscoped().filter(pick_list=pl)}


def test_a_list_carries_what_the_order_wants_and_suggests_the_bins(boss, cust_order, v1, loc_a1, branch_a, stocked):
    pl, created = new(boss, order=cust_order)
    assert created and pl.reference.startswith("PCK/") and pl.status == "open"
    assert {k: x.quantity for k, x in lines(pl).items()} == {"I1": D(5), "I2": D(2)}
    where = svc.bins_for(branch_a.pk, [v1.pk])
    assert where[v1.pk][0]["location"] == "A1"


def test_the_same_key_replays_and_only_one_list_runs_per_order(boss, cust_order):
    a, c1 = new(boss, order=cust_order)
    b, c2 = new(boss, order=cust_order)
    assert c1 and not c2 and a.pk == b.pk
    with pytest.raises(Conflict) as e:
        new(boss, order=cust_order, key="p2")
    assert e.value.code == "pick_list_active"


def test_a_short_pick_needs_a_reason_and_an_over_pick_is_refused(boss, cust_order):
    pl, _ = new(boss, order=cust_order)
    with pytest.raises(ValidationFailure) as e:
        svc.record_picks(actor=boss, pick_list=pl, entries=[svc.PickIn(1, "4")])
    assert e.value.code == "short_reason_required"
    with pytest.raises(ValidationFailure) as e:
        svc.record_picks(actor=boss, pick_list=pl, entries=[svc.PickIn(1, "6")])
    assert e.value.code == "over_pick"
    with pytest.raises(ValidationFailure) as e:
        svc.confirm_picked(actor=boss, pick_list=pl)
    assert e.value.code == "unpicked_lines"
    for bad in ("abc", "-1", "1.00001"):
        with pytest.raises(ValidationFailure):
            svc.record_picks(actor=boss, pick_list=pl, entries=[svc.PickIn(1, bad, "x")])


def test_nothing_picked_cannot_be_confirmed(boss, cust_order):
    pl, _ = new(boss, order=cust_order)
    svc.record_picks(actor=boss, pick_list=pl, entries=[svc.PickIn(1, "0", "none on shelf"), svc.PickIn(2, "0", "none on shelf")])
    with pytest.raises(ValidationFailure) as e:
        svc.confirm_picked(actor=boss, pick_list=pl)
    assert e.value.code == "nothing_picked"


def test_the_steps_run_in_order_and_cannot_be_skipped(boss, cust_order):
    pl, _ = new(boss, order=cust_order)
    with pytest.raises(Conflict):
        svc.pack(actor=boss, pick_list=pl, packages=1)  # not picked yet
    pick_all(boss, pl)
    for bad in (0, "x", 1000):
        with pytest.raises(ValidationFailure):
            svc.pack(actor=boss, pick_list=pl, packages=bad)
    svc.pack(actor=boss, pick_list=pl, packages=2, note="Fragile")
    with pytest.raises(ValidationFailure) as e:
        svc.dispatch(actor=boss, pick_list=pl, carrier=" ")
    assert e.value.code == "carrier_required"
    with pytest.raises(Conflict):
        svc.record_picks(actor=boss, pick_list=pl, entries=[svc.PickIn(1, "5")])  # picking is over


def test_dispatching_everything_fulfils_the_customer_order(boss, cust_order):
    pl, _ = new(boss, order=cust_order)
    pick_all(boss, pl)
    svc.pack(actor=boss, pick_list=pl, packages=3)
    pl = svc.dispatch(actor=boss, pick_list=pl, carrier="GIG Logistics", waybill="W-123")
    cust_order.refresh_from_db()
    assert pl.status == "dispatched" and pl.dispatched_at and cust_order.status == "fulfilled" and pl.reference in cust_order.closing_note
    assert svc.remaining(order=cust_order) == {}
    with pytest.raises(Conflict):
        new(boss, order=cust_order, key="again")  # a fulfilled order cannot be picked again


def test_a_short_dispatch_leaves_the_order_open_and_the_next_list_carries_the_rest(boss, cust_order, v1):
    pl, _ = new(boss, order=cust_order)
    pick_all(boss, pl, short={"I1": ("3", "only 3 on the shelf")})
    svc.pack(actor=boss, pick_list=pl, packages=1)
    svc.dispatch(actor=boss, pick_list=pl, carrier="Own van")
    cust_order.refresh_from_db()
    assert cust_order.status == "open" and svc.remaining(order=cust_order) == {v1.pk: D(2)}
    nxt, _ = new(boss, order=cust_order, key="p2")
    assert {k: x.quantity for k, x in lines(nxt).items()} == {"I1": D(2)}
    pick_all(boss, nxt)
    svc.pack(actor=boss, pick_list=nxt, packages=1)
    svc.dispatch(actor=boss, pick_list=nxt, carrier="Own van")
    cust_order.refresh_from_db()
    assert cust_order.status == "fulfilled"


def test_cancelling_frees_the_order_for_a_new_list_and_needs_a_reason(boss, cust_order):
    pl, _ = new(boss, order=cust_order)
    with pytest.raises(ValidationFailure):
        svc.cancel(actor=boss, pick_list=pl, reason=" ")
    assert svc.cancel(actor=boss, pick_list=pl, reason="Wrong customer").status == "cancelled"
    assert new(boss, order=cust_order, key="p2")[1]
    assert PickList.objects.unscoped().filter(status="open").count() == 1


def test_a_cancelled_order_or_an_unpaid_online_order_cannot_be_picked(boss, company, branch_a, v1, cust_order):
    quotes.cancel_order(actor=boss, order=cust_order, reason="no")
    with pytest.raises(Conflict) as e:
        new(boss, order=cust_order)
    assert e.value.code == "order_not_open"


def test_a_paid_online_order_is_picked_and_dispatching_marks_it_dispatched(boss, company, shop, v1):
    o, _u, _c = web_order(company, qty="2", variant=v1)
    with pytest.raises(Conflict) as e:
        new(boss, web=o)  # still waiting for payment
    assert e.value.code == "order_not_ready"
    pay(o)
    o = WebOrder.objects.unscoped().get(pk=o.pk)
    pl, _ = new(boss, web=o)
    assert {k: x.quantity for k, x in lines(pl).items()} == {"I1": D(2)}
    pick_all(boss, pl)
    svc.pack(actor=boss, pick_list=pl, packages=1)
    svc.dispatch(actor=boss, pick_list=pl, carrier="GIG", waybill="W1")
    o.refresh_from_db()
    assert o.status == "dispatched"


def test_picking_needs_the_permission(make_user, grant, roles, company, cust_order):
    nobody = make_user("v@x.com")
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        new(nobody, order=cust_order)


# ---- Step 7: the driver confirms delivery ------------------------------------------------------------------------
def dispatched(boss, cust_order):
    pl, _ = new(boss, order=cust_order)
    pick_all(boss, pl)
    svc.pack(actor=boss, pick_list=pl, packages=2)
    svc.dispatch(actor=boss, pick_list=pl, carrier="Driver Musa", waybill="W1")
    pl.refresh_from_db()
    return pl


def test_a_driver_confirms_delivery_with_who_received_it_and_a_repeat_changes_nothing(boss, cust_order):
    pl = dispatched(boss, cust_order)
    done = svc.deliver(actor=boss, pick_list=pl, received_by="Ada Obi", note="Left with security")
    assert (done.status, done.delivered_to, done.delivery_note, done.delivered_by_id) == ("delivered", "Ada Obi", "Left with security", boss.pk)
    stamp = done.delivered_at
    again = svc.deliver(actor=boss, pick_list=pl, received_by="Someone Else")  # the phone retried after being offline
    assert again.delivered_to == "Ada Obi" and again.delivered_at == stamp


def test_delivery_needs_a_receiver_a_dispatched_list_and_the_permission(boss, company, cust_order, make_user, grant):
    from apps.core.models import Role
    pl, _ = new(boss, order=cust_order)
    with pytest.raises(Conflict):
        svc.deliver(actor=boss, pick_list=pl, received_by="Ada")  # not dispatched yet
    pick_all(boss, pl)
    svc.pack(actor=boss, pick_list=pl, packages=1)
    svc.dispatch(actor=boss, pick_list=pl, carrier="Musa")
    with pytest.raises(ValidationFailure) as e:
        svc.deliver(actor=boss, pick_list=pl, received_by=" ")
    assert e.value.code == "receiver_required"
    packer = grant(make_user("pk7@x.com"), Role.objects.create(name="Packer7", permissions=["sales.pick.manage", "sales.pick.view"]), company).user
    with pytest.raises(PermissionFailure):
        svc.deliver(actor=packer, pick_list=pl, received_by="Ada")
    driver = grant(make_user("dr7@x.com"), Role.objects.create(name="Driver7", permissions=["sales.pick.view", "sales.pick.deliver"]), company).user
    assert svc.deliver(actor=driver, pick_list=pl, received_by="Ada").status == "delivered"


def test_a_web_order_becomes_delivered_when_its_last_pick_list_is(boss, shop, company, v1):
    o, _, _ = web_order(company, "w1", qty="2", variant=v1)
    pay(o)
    o.refresh_from_db()
    pl, _ = new(boss, web=o)
    pick_all(boss, pl)
    svc.pack(actor=boss, pick_list=pl, packages=1)
    svc.dispatch(actor=boss, pick_list=pl, carrier="Musa")
    o.refresh_from_db()
    assert o.status == WebOrder.DISPATCHED
    svc.deliver(actor=boss, pick_list=pl, received_by="Ada")
    o.refresh_from_db()
    assert o.status == WebOrder.DELIVERED
