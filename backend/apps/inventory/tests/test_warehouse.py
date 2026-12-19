# ruff: noqa: F811
"""Warehouse operations: transfers (putaway, re-binning) and cycle counts."""

from decimal import Decimal

import pytest

from apps.accounting.tests.conftest import coa, period  # noqa: F401
from apps.core.exceptions import Conflict, DomainError, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalRequest
from apps.core.services import approvals
from apps.inventory.models import (
    CycleCount,
    CycleCountLine,
    StockAdjustment,
    StockAdjustmentLine,
    StockMove,
    StockQuant,
)
from apps.inventory.services import adjustments as adj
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


def tl(v, a, b, q="1"):
    return wh.TransferLineIn(v.pk, a.pk, b.pk, q)


def transfer(boss, company, branch_a, lines, key="k1", reason="rebin", memo=""):
    return wh.create_transfer(actor=boss, company=company, branch=branch_a, client_key=key, reason_code=reason, memo=memo, lines=lines)


# ---- transfers ------------------------------------------------------------------------------------------------------
def test_a_transfer_moves_stock_between_bins_and_keeps_the_value(boss, company, branch_a, v1, loc_a1, loc_a2, stock):
    before = ledger.stock_value(branch_a.pk, v1.pk)
    t, created = transfer(boss, company, branch_a, [tl(v1, loc_a1, loc_a2, "4")])
    assert created and t.reference.startswith("TRF/") and t.status == "posted"
    assert (qty(v1, loc_a1), qty(v1, loc_a2)) == (D(6), D(4))
    assert ledger.stock_value(branch_a.pk, v1.pk) == before  # cost-neutral
    assert t.move.move_type == "transfer"
    assert ledger.verify_projection() == []


def test_the_same_key_replays_and_a_different_cart_under_it_is_refused(boss, company, branch_a, v1, loc_a1, loc_a2, stock):
    a, c1 = transfer(boss, company, branch_a, [tl(v1, loc_a1, loc_a2, "2")])
    b, c2 = transfer(boss, company, branch_a, [tl(v1, loc_a1, loc_a2, "2")])
    assert c1 and not c2 and a.pk == b.pk and qty(v1, loc_a2) == D(2)
    with pytest.raises(Conflict) as e:
        transfer(boss, company, branch_a, [tl(v1, loc_a1, loc_a2, "3")])
    assert e.value.code == "key_reused"


def test_cannot_move_more_than_is_there(boss, company, branch_a, v1, loc_a1, loc_a2, stock):
    with pytest.raises(Conflict) as e:
        transfer(boss, company, branch_a, [tl(v1, loc_a1, loc_a2, "11")])
    assert e.value.code == "insufficient_stock" and qty(v1, loc_a1) == D(10)


@pytest.mark.parametrize("bad,code", [
    (dict(q="0"), "bad_quantity"), (dict(q="-1"), "bad_quantity"), (dict(q="abc"), "bad_quantity"), (dict(same=True), "same_location"),
    (dict(reason="nope"), "bad_reason"), (dict(reason="other"), "memo_required"), (dict(lines=[]), "no_lines"), (dict(key=" "), "client_key_required"),
    (dict(other_branch=True), "location_branch_mismatch")])
def test_bad_transfers_are_refused(boss, company, branch_a, v1, loc_a1, loc_a2, loc_b1, stock, bad, code):
    lines = bad.get("lines", [tl(v1, loc_a1, loc_a1 if bad.get("same") else loc_b1 if bad.get("other_branch") else loc_a2, bad.get("q", "1"))])
    with pytest.raises(ValidationFailure) as e:
        transfer(boss, company, branch_a, lines, key=bad.get("key", "kb"), reason=bad.get("reason", "rebin"))
    assert e.value.code == code


def test_reversing_puts_stock_back_once_and_needs_a_reason(boss, company, branch_a, v1, loc_a1, loc_a2, stock):
    t, _ = transfer(boss, company, branch_a, [tl(v1, loc_a1, loc_a2, "4")])
    with pytest.raises(ValidationFailure):
        wh.reverse_transfer(actor=boss, transfer=t, reason=" ")
    t = wh.reverse_transfer(actor=boss, transfer=t, reason="Wrong bin")
    assert t.status == "reversed" and (qty(v1, loc_a1), qty(v1, loc_a2)) == (D(10), D(0))
    with pytest.raises(Conflict) as e:
        wh.reverse_transfer(actor=boss, transfer=t, reason="again")
    assert e.value.code == "already_reversed"
    assert StockMove.objects.unscoped().filter(move_type="reversal").count() == 1


def test_transfers_need_the_permission(make_user, grant, roles, company, branch_a, v1, loc_a1, loc_a2, stock):
    nobody = make_user("v@x.com")
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        transfer(nobody, company, branch_a, [tl(v1, loc_a1, loc_a2)])


# ---- cycle counts ---------------------------------------------------------------------------------------------------
@pytest.fixture
def accounts(company, boss, coa):
    return adj.set_inventory_accounts(actor=boss, company=company, inventory=coa["1200"], adjustment=coa["5100"])


@pytest.fixture
def policy(company, boss, roles):
    return approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "stock_adjustment", "name": "adj", "min_amount": D(0)},
                                 steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}])


@pytest.fixture
def manager(make_user, roles, grant, company):
    return grant(make_user("mgr@x.com"), roles["approver1"], company).user


def open_count(boss, company, branch_a, loc, key="c1", **kw):
    return wh.open_count(actor=boss, company=company, branch=branch_a, location=loc, client_key=key, **kw)


def cin(v, n):
    return wh.CountIn(v.pk, n)


def lines(c):
    return {x.variant_id: x for x in CycleCountLine.objects.unscoped().filter(count=c)}


def test_opening_freezes_what_the_system_expects(boss, company, branch_a, v1, v2, loc_a1, loc_a2, stock):
    c, created = open_count(boss, company, branch_a, loc_a1)
    assert created and c.reference.startswith("CNT/") and c.status == "open" and c.blind
    assert {k: x.expected for k, x in lines(c).items()} == {v1.pk: D(10), v2.pk: D(4)}
    again, created2 = open_count(boss, company, branch_a, loc_a1)
    assert again.pk == c.pk and not created2
    with pytest.raises(Conflict) as e:
        open_count(boss, company, branch_a, loc_a1, key="other")
    assert e.value.code == "count_already_open"
    assert not lines(open_count(boss, company, branch_a, loc_a2, key="empty")[0])  # an empty bin can still be counted


def test_a_count_with_no_differences_closes_without_an_adjustment(boss, company, branch_a, v1, v2, loc_a1, stock):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "10"), cin(v2, "4")])
    c = wh.finish_count(actor=boss, count=c)
    assert c.status == "closed" and c.adjustment_id is None and StockAdjustment.objects.unscoped().count() == 0


def test_uncounted_items_stop_the_count_from_finishing(boss, company, branch_a, v1, loc_a1, stock):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "10")])
    with pytest.raises(ValidationFailure) as e:
        wh.finish_count(actor=boss, count=c)
    assert e.value.code == "uncounted_lines"


def test_differences_become_an_adjustment_that_changes_nothing_until_approved(boss, manager, company, branch_a, v1, v2, loc_a1, stock, policy, accounts, period):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "8"), cin(v2, "5")])  # 2 short, 1 over
    c = wh.finish_count(actor=boss, count=c, note="Aisle 1")
    a = c.adjustment
    assert c.status == "closed" and a.status == "pending_approval" and a.reason_code == "count_correction" and c.reference in a.memo
    assert {(x.variant_id, x.quantity_delta, x.unit_cost) for x in StockAdjustmentLine.objects.unscoped().filter(adjustment=a)} == {(v1.pk, D(-2), None), (v2.pk, D(1), D(3))}  # gain costed at last cost
    assert (qty(v1, loc_a1), qty(v2, loc_a1)) == (D(10), D(4))
    req = ApprovalRequest.objects.unscoped().get(doc_type="stock_adjustment", doc_id=str(a.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    a.refresh_from_db()
    adj.post_adjustment(actor=boss, adjustment=a)
    assert (qty(v1, loc_a1), qty(v2, loc_a1)) == (D(8), D(5))  # the shelf now matches the count


def test_without_an_approval_policy_nothing_is_created(boss, company, branch_a, v1, v2, loc_a1, stock, accounts):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "9"), cin(v2, "4")])
    with pytest.raises(Exception) as e:
        wh.finish_count(actor=boss, count=c)
    assert getattr(e.value, "code", "") == "no_approval_policy"
    c.refresh_from_db()
    assert c.status == "open" and StockAdjustment.objects.unscoped().count() == 0  # rolled back: the count can be finished again


def test_stock_that_moved_during_the_count_must_be_recounted(boss, company, branch_a, v1, v2, loc_a1, loc_a2, stock, move):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "10"), cin(v2, "4")])
    transfer(boss, company, branch_a, [tl(v1, loc_a1, loc_a2, "3")])  # someone moves 3 away mid-count
    with pytest.raises(Conflict) as e:
        wh.finish_count(actor=boss, count=c)
    assert e.value.code == "stock_moved"
    assert wh.refresh_moved(actor=boss, count=c) == 1
    row = lines(c)[v1.pk]
    assert (row.expected, row.counted) == (D(7), None)  # only the moved item is counted again
    assert lines(c)[v2.pk].counted == D(4)
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "7")])
    assert wh.finish_count(actor=boss, count=c).adjustment_id is None


def test_an_item_not_expected_on_the_shelf_can_be_added(boss, company, branch_a, v1, v2, loc_a1, loc_a2, stock, policy, accounts):
    c, _ = open_count(boss, company, branch_a, loc_a2)  # empty bin
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "2")])
    assert lines(c)[v1.pk].expected == D(0)
    c = wh.finish_count(actor=boss, count=c)
    assert [(x.quantity_delta, x.unit_cost) for x in StockAdjustmentLine.objects.unscoped().filter(adjustment=c.adjustment)] == [(D(2), D(6))]


def test_more_than_expected_of_a_never_received_item_cannot_be_costed(boss, company, branch_a, v1, v2, loc_a1, stock, policy, accounts):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    from apps.catalog.services import catalogue as cat
    never = cat.create_product(actor=boss, company=company, name="Never", unit=v1.product.unit, sku="NEVER").default_variant()
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "10"), cin(v2, "4"), cin(never, "1")])
    with pytest.raises(ValidationFailure) as e:
        wh.finish_count(actor=boss, count=c)
    assert e.value.code == "no_cost_for_gain"


@pytest.mark.parametrize("bad,code", [("-1", "bad_quantity"), ("x", "bad_quantity")])
def test_bad_counted_quantities_are_refused(boss, company, branch_a, v1, loc_a1, stock, bad, code):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    with pytest.raises(ValidationFailure) as e:
        wh.enter_counts(actor=boss, count=c, entries=[cin(v1, bad)])
    assert e.value.code == code


def test_cancel_needs_a_reason_frees_the_location_and_closes_the_count(boss, company, branch_a, v1, loc_a1, stock):
    c, _ = open_count(boss, company, branch_a, loc_a1)
    with pytest.raises(ValidationFailure):
        wh.cancel_count(actor=boss, count=c, reason=" ")
    c = wh.cancel_count(actor=boss, count=c, reason="Wrong shelf")
    assert c.status == "cancelled"
    with pytest.raises(Conflict) as e:
        wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "1")])
    assert e.value.code == "count_not_open"
    assert open_count(boss, company, branch_a, loc_a1, key="again")[1]
    assert CycleCount.objects.unscoped().filter(status="open").count() == 1


def test_counts_need_the_permission(make_user, grant, roles, company, branch_a, loc_a1, stock):
    nobody = make_user("v@x.com")
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        open_count(nobody, company, branch_a, loc_a1)


def test_the_person_who_counted_cannot_approve_the_adjustment_their_count_created(boss, manager, company, branch_a, v1, v2, loc_a1, stock, policy, accounts, period, roles, grant):
    grant(boss, roles["approver1"], company)  # the counter also holds the approver role
    c, _ = open_count(boss, company, branch_a, loc_a1)
    wh.enter_counts(actor=boss, count=c, entries=[cin(v1, "8"), cin(v2, "4")])
    a = wh.finish_count(actor=boss, count=c).adjustment
    req = ApprovalRequest.objects.unscoped().get(doc_type="stock_adjustment", doc_id=str(a.pk))
    with pytest.raises(DomainError) as e:
        approvals.decide(actor=boss, request_id=req.pk, decision="approve")
    assert e.value.code == "sod_creator"
    a.refresh_from_db()
    assert a.status == "pending_approval" and qty(v1, loc_a1) == D(10)
