"""Doc 31 step 3: reservations, availability, holds, FEFO/FIFO allocation, recalls, replenishment, finder."""

import threading
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection

from apps.catalog.services import catalogue as cat
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.inventory.models import (
    LedgerImmutable,
    ReorderLevel,
    StockHoldEvent,
    StockQuant,
    StockReservationEvent,
)
from apps.inventory.services import allocation, finder, holds, recall, replenishment
from apps.inventory.services import availability as av
from apps.inventory.tests.conftest import issue, receive

pytestmark = pytest.mark.django_db
D = Decimal
TODAY = date(2026, 11, 20)


def r(boss, company, branch, src_id, variant, qty, src_type="sales_order", batch=None):
    return av.reserve(actor=boss, company=company, branch=branch, source_type=src_type, source_id=src_id, lines=[av.ReserveIn(variant.pk, qty, batch)])


def ledger_equals_projection(branch):
    """Every test ends here: the quants must equal the sum of the move lines."""
    from django.db.models import Sum

    from apps.inventory.models import StockMoveLine
    for q in StockQuant.objects.unscoped().filter(branch=branch):
        into = StockMoveLine.objects.unscoped().filter(to_location=q.location, variant=q.variant, batch=q.batch).aggregate(t=Sum("quantity"))["t"] or 0
        out = StockMoveLine.objects.unscoped().filter(from_location=q.location, variant=q.variant, batch=q.batch).aggregate(t=Sum("quantity"))["t"] or 0
        assert q.quantity == into - out


# --- reservations ---------------------------------------------------------------------------------------------
def test_reserving_reduces_available_but_not_on_hand(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    r(boss, company, branch_a, "SO-1", v1, 4)
    p = av.position(branch_a.pk, v1.pk)
    assert (p.on_hand, p.reserved, p.available) == (D(10), D(4), D(6))
    ledger_equals_projection(branch_a)


def test_reserve_more_than_available_is_refused_and_nothing_is_reserved(boss, company, branch_a, v1, v2, loc_a1, move):
    receive(move, v1, loc_a1, 5, "5")
    receive(move, v2, loc_a1, 1, "5")
    with pytest.raises(Conflict) as e:
        av.reserve(actor=boss, company=company, branch=branch_a, source_type="sales_order", source_id="SO-2",
                   lines=[av.ReserveIn(v1.pk, 2), av.ReserveIn(v2.pk, 3)])
    assert e.value.code == "insufficient_available"
    assert StockReservationEvent.objects.unscoped().count() == 0


def test_a_retry_reserves_only_the_difference(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    r(boss, company, branch_a, "SO-3", v1, 4)
    r(boss, company, branch_a, "SO-3", v1, 4)
    assert av.position(branch_a.pk, v1.pk).reserved == D(4)
    r(boss, company, branch_a, "SO-3", v1, 6)
    assert av.position(branch_a.pk, v1.pk).reserved == D(6)


def test_release_gives_stock_back_and_rows_are_never_edited(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    r(boss, company, branch_a, "SO-4", v1, 4)
    assert av.release(actor=boss, company=company, branch=branch_a, source_type="sales_order", source_id="SO-4") == 1
    assert av.position(branch_a.pk, v1.pk).available == D(10)
    assert av.release(actor=boss, company=company, branch=branch_a, source_type="sales_order", source_id="SO-4") == 0
    with pytest.raises(LedgerImmutable):
        StockReservationEvent.objects.unscoped().update(quantity=1)
    with pytest.raises(Exception):  # noqa: B017  the database trigger refuses too
        with connection.cursor() as c:
            c.execute("UPDATE inventory_stockreservationevent SET quantity = 99")


def test_selling_reserved_stock_is_refused_but_the_reserving_document_can_take_it(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    r(boss, company, branch_a, "SO-5", v1, 8)
    with pytest.raises(Conflict) as e:
        issue(move, v1, loc_a1, 5)
    assert e.value.code == "stock_not_available"
    issue(move, v1, loc_a1, 2)  # the 2 free units may go
    from apps.inventory.services.ledger import Line
    move([Line(variant_id=v1.pk, quantity=D(8), from_location_id=loc_a1.pk)], move_type="issue", reserved_for=("sales_order", "SO-5"))
    p = av.position(branch_a.pk, v1.pk)
    assert (p.on_hand, p.reserved) == (D(0), D(0))
    ledger_equals_projection(branch_a)


def test_reservation_needs_permission(make_user, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 3, "5")
    with pytest.raises(PermissionFailure):
        av.reserve(actor=make_user("nobody@x.com"), company=company, branch=branch_a, source_type="x", source_id="1", lines=[av.ReserveIn(v1.pk, 1)])


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_reservations_for_the_last_unit_exactly_one_wins(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 1, "5")
    results = []
    gate = threading.Barrier(2)

    def worker(n):
        try:
            gate.wait(timeout=10)
            av.reserve(actor=boss, company=company, branch=branch_a, source_type="sales_order", source_id=f"RACE-{n}", lines=[av.ReserveIn(v1.pk, 1)])
            results.append("ok")
        except Conflict as e:
            results.append(e.code)
        finally:
            connection.close()

    ts = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert sorted(results) == ["insufficient_available", "ok"]
    assert av.position(branch_a.pk, v1.pk).reserved == D(1)


# --- holds ---------------------------------------------------------------------------------------------------
def test_quarantined_stock_is_on_hand_but_not_available_and_cannot_be_sold_or_reserved(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, quantity="6", reason_code="quarantine")
    p = av.position(branch_a.pk, v1.pk)
    assert (p.on_hand, p.held, p.available) == (D(10), D(6), D(4))
    with pytest.raises(Conflict):
        r(boss, company, branch_a, "SO-6", v1, 5)
    with pytest.raises(Conflict) as e:
        issue(move, v1, loc_a1, 5)
    assert e.value.code == "stock_not_available"
    issue(move, v1, loc_a1, 4)
    ledger_equals_projection(branch_a)


def test_cannot_hold_more_than_is_on_hand_and_not_already_held(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 5, "5")
    holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, quantity="4", reason_code="inspection")
    with pytest.raises(Conflict) as e:
        holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, quantity="2", reason_code="inspection")
    assert e.value.code == "hold_exceeds_stock"


def test_release_needs_a_reason_and_frees_the_stock(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 5, "5")
    h = holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, quantity="5", reason_code="inspection")
    with pytest.raises(ValidationFailure) as e:
        holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason=" ")
    assert e.value.code == "reason_required"
    holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason="passed inspection")
    assert av.position(branch_a.pk, v1.pk).available == D(5)
    with pytest.raises(Conflict) as e:
        holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason="again")
    assert e.value.code == "already_released"
    assert StockHoldEvent.objects.unscoped().count() == 2


def test_releasing_high_value_stock_needs_a_second_person_who_can_approve(boss, make_user, grant, roles, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "100")  # 1,000 of stock
    holds.set_hold_limit(actor=boss, company=company, limit="500")
    h = holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, quantity="10", reason_code="quarantine")
    with pytest.raises(PermissionFailure) as e:
        holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason="ok", quantity="6")
    assert e.value.code == "second_person_required"
    with pytest.raises(PermissionFailure):  # the same person is not a second person
        holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason="ok", quantity="6", second_person=boss)
    clerk = make_user("clerk@x.com")  # exists but may not approve
    with pytest.raises(PermissionFailure):
        holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason="ok", quantity="6", second_person=clerk)
    other = grant(make_user("other@x.com"), roles["admin"], company).user
    ev = holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason="ok", quantity="6", second_person=other)
    assert ev.approved_by_id == other.pk and ev.value == D("600")
    holds.release_hold(actor=boss, company=company, hold_ref=h.hold_ref, reason="small", quantity="4")  # 400 is under the limit


def test_hold_limit_must_be_a_sane_number(boss, company):
    with pytest.raises(ValidationFailure):
        holds.set_hold_limit(actor=boss, company=company, limit="-1")
    assert holds.set_hold_limit(actor=boss, company=company, limit="").hold_release_limit is None


# --- FEFO / FIFO ---------------------------------------------------------------------------------------------
@pytest.fixture
def vexp(company, boss, unit):
    return cat.create_product(actor=boss, company=company, name="Milk", unit=unit, sku="MILK", track_batches=True, track_expiry=True).default_variant()


def mk(boss, v, no, days):
    return cat.create_batch(actor=boss, variant=v, batch_number=no, expiry_on=TODAY + timedelta(days=days))


def test_fefo_takes_the_earliest_expiry_first_and_never_expired_stock(boss, company, branch_a, vexp, loc_a1, loc_a2, move):
    late, soon, dead = mk(boss, vexp, "LATE", 90), mk(boss, vexp, "SOON", 10), mk(boss, vexp, "DEAD", -5)
    receive(move, vexp, loc_a1, 5, "2", batch_id=late.pk)
    receive(move, vexp, loc_a2, 5, "2", batch_id=soon.pk)
    receive(move, vexp, loc_a1, 5, "2", batch_id=dead.pk)
    picks, short, method = allocation.plan(branch_id=branch_a.pk, variant_id=vexp.pk, quantity=D(7), today=TODAY)
    assert method == "fefo" and short == 0
    assert [(p.batch_number, p.quantity) for p in picks] == [("SOON", D(5)), ("LATE", D(2))]
    picks, short, _ = allocation.plan(branch_id=branch_a.pk, variant_id=vexp.pk, quantity=D(20), today=TODAY)
    assert short == D(10) and "DEAD" not in [p.batch_number for p in picks]
    assert av.position(branch_a.pk, vexp.pk, today=TODAY).expired == D(5)
    assert av.position(branch_a.pk, vexp.pk, today=TODAY).available == D(10)


def test_a_held_batch_is_skipped_by_allocation_and_the_pick_records_bins_and_batches(boss, company, branch_a, vexp, loc_a1, loc_a2, move):
    soon, later = mk(boss, vexp, "S", 10), mk(boss, vexp, "L", 30)
    receive(move, vexp, loc_a1, 5, "2", batch_id=soon.pk)
    receive(move, vexp, loc_a2, 5, "2", batch_id=later.pk)
    holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=vexp.pk, quantity="5", reason_code="recall", batch_id=soon.pk)
    rows, short = allocation.allocate(actor=boss, company=company, branch=branch_a, source_type="pick_list", source_id="P1", variant_id=vexp.pk, quantity="3", today=TODAY)
    assert short == 0 and [(x.batch_id, x.location_id, x.quantity, x.method) for x in rows] == [(later.pk, loc_a2.pk, D(3), "fefo")]
    again, _ = allocation.allocate(actor=boss, company=company, branch=branch_a, source_type="pick_list", source_id="P1", variant_id=vexp.pk, quantity="3", today=TODAY)
    assert [x.pk for x in again] == [x.pk for x in rows]
    with pytest.raises(Conflict):
        allocation.allocate(actor=boss, company=company, branch=branch_a, source_type="pick_list", source_id="P2", variant_id=vexp.pk, quantity="9", today=TODAY)


def test_non_expiry_products_are_fifo_by_oldest_batch_then_bin(boss, company, branch_a, vbatch, loc_a1, loc_a2, move):
    b1 = cat.create_batch(actor=boss, variant=vbatch, batch_number="OLD")
    b2 = cat.create_batch(actor=boss, variant=vbatch, batch_number="NEW")
    receive(move, vbatch, loc_a1, 4, "2", batch_id=b2.pk)
    receive(move, vbatch, loc_a2, 4, "2", batch_id=b1.pk)
    picks, short, method = allocation.plan(branch_id=branch_a.pk, variant_id=vbatch.pk, quantity=D(6), today=TODAY)
    assert method == "fifo" and [(p.batch_number, p.quantity) for p in picks] == [("OLD", D(4)), ("NEW", D(2))]


def test_allocation_leaves_out_stock_reserved_for_other_documents(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    r(boss, company, branch_a, "SO-9", v1, 7)
    _, short, _ = allocation.plan(branch_id=branch_a.pk, variant_id=v1.pk, quantity=D(5), today=TODAY)
    assert short == D(2)
    _, short, _ = allocation.plan(branch_id=branch_a.pk, variant_id=v1.pk, quantity=D(5), today=TODAY, reserved_for=("sales_order", "SO-9"))
    assert short == 0


# --- recall --------------------------------------------------------------------------------------------------
def test_recall_holds_all_remaining_stock_of_the_batches_in_every_branch_and_traces_moves(boss, company, branch_a, branch_b, vbatch, loc_a1, loc_b1, move):
    b = cat.create_batch(actor=boss, variant=vbatch, batch_number="BAD")
    other = cat.create_batch(actor=boss, variant=vbatch, batch_number="GOOD")
    receive(move, vbatch, loc_a1, 10, "2", batch_id=b.pk)
    receive(move, vbatch, loc_a1, 10, "2", batch_id=other.pk)
    receive(move, vbatch, loc_b1, 4, "2", batch_id=b.pk, branch=branch_b)
    issue(move, vbatch, loc_a1, 3, batch_id=b.pk, source_type="sale", source_id="S-1")
    rc, placed = recall.start_recall(actor=boss, company=company, batch_ids=[b.pk], reason="contamination")
    assert sorted((h.branch_id, h.quantity) for h in placed) == sorted([(branch_a.pk, D(7)), (branch_b.pk, D(4))])
    assert av.position(branch_a.pk, vbatch.pk).available == D(10)  # only GOOD is left to sell
    with pytest.raises(Conflict):
        issue(move, vbatch, loc_a1, 11, batch_id=b.pk)
    rows = recall.trace(actor=boss, recall=rc)
    assert {(x["move_type"], x["source_id"]) for x in rows if x["source_type"] == "sale"} == {("issue", "S-1")}
    assert all(x["batch"] == "BAD" for x in rows)
    with pytest.raises(Conflict) as e:
        recall.close_recall(actor=boss, recall=rc, note="done")
    assert e.value.code == "holds_open"
    for h in holds.open_holds(company.pk):
        holds.release_hold(actor=boss, company=company, hold_ref=h["hold_ref"], reason="destroyed per recall")
    assert recall.close_recall(actor=boss, recall=rc, note="all destroyed").status == "closed"


def test_recall_needs_a_reason_and_real_batches(boss, company, vbatch):
    with pytest.raises(ValidationFailure):
        recall.start_recall(actor=boss, company=company, batch_ids=[], reason="x")
    with pytest.raises(ValidationFailure):
        recall.start_recall(actor=boss, company=company, batch_ids=[999999], reason="x")


# --- replenishment ---------------------------------------------------------------------------------------------
def test_suggestions_use_reorder_level_lead_time_and_sales_rate(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 40, "5")
    for _ in range(3):
        issue(move, v1, loc_a1, 5, source_type="sale")  # 15 sold in the last 30 days: 0.5 a day; 25 left
    lv = ReorderLevel.objects.unscoped().create(company=company, branch=branch_a, variant=v1, min_quantity=D(20), lead_time_days=10)
    assert replenishment.suggest(actor=boss, branch=branch_a, days=30) == []  # cover = 0.5 x 10 + 20 = 25, and 25 is on hand
    lv.min_quantity = D(30)
    lv.save()
    s = replenishment.suggest(actor=boss, branch=branch_a, days=30)  # cover 35, have 25
    assert len(s) == 1 and s[0]["daily_rate"] == "0.5000" and s[0]["suggested_quantity"] == "10.0000"


def test_nothing_suggested_when_stock_covers_demand_and_incoming_counts(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    ReorderLevel.objects.unscoped().create(company=company, branch=branch_a, variant=v1, min_quantity=D(20), lead_time_days=0)
    assert replenishment.suggest(actor=boss, branch=branch_a)[0]["suggested_quantity"] == "10.0000"
    assert replenishment.suggest(actor=boss, branch=branch_a, incoming={v1.pk: D(10)}) == []


# --- finder ----------------------------------------------------------------------------------------------------
def test_finder_returns_packs_bins_and_availability_by_sku_or_name(boss, company, branch_a, v1, loc_a1, move):
    receive(move, v1, loc_a1, 10, "5")
    r(boss, company, branch_a, "SO-F", v1, 3)
    for q in ("I1", "Item"):
        hit = finder.find(actor=boss, branch=branch_a, query=q)[0]
        assert hit["sku"] == "I1" and hit["availability"]["available"] == "7.0000" and hit["bins"][0]["location"] == "A1"
    assert finder.find(actor=boss, branch=branch_a, query="nothing-like-this") == []
