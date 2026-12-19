# ruff: noqa: F811
"""Selling batch-tracked stock: the till takes first-expiry-first-out, never expired or held stock, and a recall can find who bought what."""

from datetime import date, timedelta

import pytest

from apps.catalog.services import catalogue as cat
from apps.core.exceptions import Conflict
from apps.inventory.services import holds, recall
from apps.inventory.services.ledger import Line, post_move
from apps.sales.models import SaleLineBatch
from apps.sales.services import recall_trace
from apps.sales.tests.conftest import D, L, P, accounts, sell, stocked, till1  # noqa: F401

pytestmark = pytest.mark.django_db
TODAY = date(2026, 11, 15)  # the day of the sale in these tests


@pytest.fixture
def milk(boss, company, unit):
    return cat.create_product(actor=boss, company=company, name="Milk", unit=unit, sku="MILK", track_batches=True, track_expiry=True).default_variant()


@pytest.fixture
def stock_milk(boss, company, branch_a, loc_a1, milk):
    b = {n: cat.create_batch(actor=boss, variant=milk, batch_number=n, expiry_on=TODAY + timedelta(days=d)) for n, d in (("SOON", 5), ("LATE", 60), ("DEAD", -3))}
    for i, (n, q) in enumerate((("SOON", 3), ("LATE", 10), ("DEAD", 4))):
        post_move(actor=boss, company=company, branch=branch_a, move_type="receipt", source_type="seed", source_id=f"m{i}",
                  lines=[Line(variant_id=milk.pk, quantity=D(q), to_location_id=loc_a1.pk, unit_cost=D(1), batch_id=b[n].pk)])
    return b


def test_a_sale_takes_the_earliest_expiry_batch_first_and_records_the_batches(sell, till1, milk, stock_milk):
    sale = sell(till1, [L(milk, 5, "10")], [P("cash", "50")])[0]
    got = [(x.batch_number, x.quantity) for x in SaleLineBatch.objects.unscoped().filter(sale_line__sale=sale).order_by("expiry_on")]
    assert got == [("SOON", D(3)), ("LATE", D(2))]  # the expired batch is never sold


def test_expired_stock_cannot_be_sold_even_if_it_is_all_that_is_left(sell, till1, milk, stock_milk):
    sell(till1, [L(milk, 13, "10")], [P("cash", "130")], txn="t1")  # all of SOON and LATE
    with pytest.raises(Conflict) as e:
        sell(till1, [L(milk, 1, "10")], [P("cash", "10")], txn="t2")
    assert e.value.code == "insufficient_stock"


def test_held_stock_is_not_sold(sell, boss, company, branch_a, till1, milk, stock_milk):
    holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=milk.pk, quantity="3", reason_code="inspection", batch_id=stock_milk["SOON"].pk)
    sale = sell(till1, [L(milk, 2, "10")], [P("cash", "20")])[0]
    assert {x.batch_number for x in SaleLineBatch.objects.unscoped().filter(sale_line__sale=sale)} == {"LATE"}


def test_a_recall_holds_what_is_left_and_lists_the_customers_who_bought_it(sell, boss, company, till1, milk, stock_milk):
    sale = sell(till1, [L(milk, 4, "10")], [P("cash", "40")])[0]  # 3 from SOON, 1 from LATE
    rc, placed = recall.start_recall(actor=boss, company=company, batch_ids=[stock_milk["SOON"].pk], reason="spoiled")
    assert placed == []  # SOON is sold out, so there was nothing left to hold
    t = recall_trace.trace_sales(actor=boss, recall=rc)
    assert [(d["sale"], d["batch"], d["quantity"]) for d in t["detail"]] == [(sale.receipt_no, "SOON", "3.0000")]
    assert t["by_customer"] == [{"customer_id": None, "quantity": "3.0000", "sales": [sale.pk]}]
