# ruff: noqa: F811, F401
"""Step 7 exit tests for the online shop: oversell, a repeated payment notice, online against till for the last unit, returns of online orders,
delivery zones, and stock set aside when payment is confirmed."""

import pytest

from apps.accounting.models import JournalEntry
from apps.accounting.selectors import reports
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalRequest
from apps.core.services import approvals
from apps.inventory.models import StockQuant
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy, pr  # noqa: F401
from apps.sales.models import Sale, SaleLine, WebOrder
from apps.sales.services import delivery
from apps.sales.services import returns as rt
from apps.sales.services import sales as sale_svc
from apps.sales.services import web as svc
from apps.sales.tests.conftest import SOLD_AT, D, L, P, accounts, stocked, till1  # noqa: F401
from apps.sales.tests.test_web import calls, on_hand, order, pay, shop, sk  # noqa: F401

pytestmark = pytest.mark.django_db


def test_two_orders_for_the_last_units_only_one_is_fulfilled(shop, company, v1, loc_a1, till1):
    a, _, _ = order(company, "k1", qty="6", variant=v1)
    b, _, _ = order(company, "k2", qty="6", variant=v1)  # both fit while neither is paid
    assert pay(a) and pay(b)
    a.refresh_from_db(), b.refresh_from_db()
    assert a.status != "pending_payment" and a.sale_id is not None
    assert b.sale_id is None and "stock is gone" in b.payment_issue  # paid, not posted, told to refund
    assert on_hand(v1, loc_a1) == D(4)  # only one sale went out


def test_the_same_payment_notice_twice_makes_one_order_and_one_journal(shop, company, v1):
    o, _, _ = order(company, "k1", qty="2", variant=v1)
    pay(o), pay(o)
    assert WebOrder.objects.unscoped().count() == 1
    assert Sale.objects.unscoped().count() == 1
    assert JournalEntry.objects.unscoped().filter(source_type="sale").count() == 1


def test_payment_confirmation_sets_the_goods_aside_before_anything_else_can_take_them(shop, company, v1, loc_a1, till1, boss, monkeypatch):
    from apps.inventory.services import availability
    o, _, _ = order(company, "k1", qty="9", variant=v1)
    monkeypatch.setattr(svc, "post_order", lambda order: True)  # stop after the reservation, as if posting were delayed
    pay(o)
    assert availability.available(till1.branch_id, v1.pk) == D(1)
    with pytest.raises(Conflict):  # a till sale for 2 now cannot have them
        sale_svc.record_sale(actor=boss, terminal=till1, client_txn_id="t1", sold_at=SOLD_AT, lines=[L(v1, 2, "10")], payments=[P("cash", "20")])


def test_online_and_till_for_the_last_unit_one_wins(shop, company, v1, loc_a1, till1, boss):
    # the till takes 9 of the 10 first; the online buyer then pays for 2: the till won, the online order is told to refund
    o, _, _ = order(company, "k1", qty="2", variant=v1)  # fits while it is in the customer's cart
    sale_svc.record_sale(actor=boss, terminal=till1, client_txn_id="t9", sold_at=SOLD_AT, lines=[L(v1, 9, "10")], payments=[P("cash", "90")])
    pay(o)
    o.refresh_from_db()
    assert o.sale_id is None and o.payment_issue
    assert on_hand(v1, loc_a1) == D(1)


def test_online_first_then_the_till_is_refused(shop, company, v1, loc_a1, till1, boss):
    o, _, _ = order(company, "k1", qty="10", variant=v1)
    pay(o)
    with pytest.raises(Conflict):
        sale_svc.record_sale(actor=boss, terminal=till1, client_txn_id="t1", sold_at=SOLD_AT, lines=[L(v1, 1, "10")], payments=[P("cash", "10")])
    assert on_hand(v1, loc_a1) == D(0)


def test_a_returned_online_order_puts_stock_back_and_posts_a_reversal(shop, company, v1, loc_a1, boss, roles, make_user, grant):
    o, _, _ = order(company, "k1", qty="2", variant=v1)
    pay(o)
    o.refresh_from_db()
    assert on_hand(v1, loc_a1) == D(8)
    mgr = grant(make_user("webmgr@x.com"), roles["approver1"], company).user
    approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "sale_return", "name": "ret", "min_amount": D(0)},
                          steps=[{"order": 1, "name": "M", "approver_role": roles["approver1"]}])
    sl = SaleLine.objects.unscoped().get(sale=o.sale)
    ret, _ = rt.create_return(actor=boss, sale=o.sale, client_key="r1", reason="Changed mind", refund_method="bank", lines=[rt.ReturnLineIn(sl.pk, D(2))])
    rt.submit_return(actor=boss, ret=ret)
    approvals.decide(actor=mgr, request_id=ApprovalRequest.objects.unscoped().get(doc_type="sale_return", doc_id=str(ret.pk)).pk, decision="approve")
    ret.refresh_from_db()
    rt.complete_return(actor=boss, ret=ret)
    assert on_hand(v1, loc_a1) == D(10)
    tb = {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}
    assert tb["4100"]["debit"] - tb["4100"]["credit"] == D(0)  # the sale of 20 is fully reversed


# ---- delivery zones -----------------------------------------------------------------------------------------
def test_zones_are_typed_by_the_company_and_the_customer_must_choose_one(shop, boss, company, v1, coa):
    z = delivery.save_zone(actor=boss, company=company, name="Lagos Island", fee="1500", areas="Ikoyi, VI")
    with pytest.raises(ValidationFailure) as e:
        order(company, "k1", qty="1", variant=v1)
    assert e.value.code == "zone_required"
    with pytest.raises(ValidationFailure) as e:
        order(company, "k2", qty="1", variant=v1, zone_id=99999)
    assert e.value.code == "unknown_zone"
    with pytest.raises(Conflict) as e:
        order(company, "k3", qty="1", variant=v1, zone_id=z.pk)
    assert e.value.code == "delivery_account_missing"  # a fee needs an income account first
    assert [x["name"] for x in svc.catalogue(company.code)["delivery_zones"]] == ["Lagos Island"]


def test_the_fee_is_added_to_the_total_charged_and_booked_to_its_income_account(shop, boss, company, v1, coa):
    from apps.sales.models import StoreSettings
    StoreSettings.objects.unscoped().filter(company=company).update(delivery_income=coa["4100"])
    z = delivery.save_zone(actor=boss, company=company, name="Mainland", fee="1500")
    o, _, _ = order(company, "k1", qty="2", variant=v1, zone_id=z.pk)
    assert (o.subtotal, o.delivery_fee, o.total) == (D(20), D(1500), D(1520))
    pay(o)
    o.refresh_from_db()
    assert o.sale_id is not None and o.total == D(1520)
    assert JournalEntry.objects.unscoped().filter(source_type="web_delivery_fee").count() == 1
    pay(o)  # a repeat notice books the fee once
    assert JournalEntry.objects.unscoped().filter(source_type="web_delivery_fee").count() == 1


def test_a_zero_fee_zone_needs_no_account_and_zone_edits_need_the_permission(shop, boss, company, v1, make_user, roles, grant):
    z = delivery.save_zone(actor=boss, company=company, name="Pickup", fee="0")
    o, _, _ = order(company, "k1", qty="1", variant=v1, zone_id=z.pk)
    assert o.delivery_fee == D(0)
    nobody = grant(make_user("dz@x.com"), roles["viewer"], company).user
    with pytest.raises(PermissionFailure):
        delivery.save_zone(actor=nobody, company=company, name="X", fee="1")
    for bad in ("-1", "x", "1.00001"):
        with pytest.raises(ValidationFailure):
            delivery.save_zone(actor=boss, company=company, name="Y", fee=bad)
    with pytest.raises(ValidationFailure):
        delivery.save_zone(actor=boss, company=company, name="Pickup", fee="0")  # duplicate name
    delivery.save_zone(actor=boss, company=company, name="Pickup", fee="0", is_active=False, zone=z)
    assert svc.catalogue(company.code)["delivery_zones"] == []


def test_stock_quantity_is_untouched_by_an_unpaid_order(shop, company, v1, loc_a1):
    order(company, "k1", qty="5", variant=v1)
    assert StockQuant.objects.unscoped().get(variant=v1, location=loc_a1).quantity == D(10)
