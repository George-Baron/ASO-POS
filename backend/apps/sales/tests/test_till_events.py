# ruff: noqa: F811
"""Holds, lines removed before payment, reprints and the void report. None of them touches stock or the ledger."""

from datetime import UTC, date, datetime

import pytest

from apps.accounting.models import JournalEntry
from apps.inventory.models import StockQuant
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy  # noqa: F401
from apps.sales.models import HeldSale, LineVoid, ReceiptReprint
from apps.sales.services import shifts as sh
from apps.sales.tests.conftest import D, accounts, stocked, till1, till2  # noqa: F401
from apps.sales.tests.test_sync import (  # noqa: F401
    BOSS,
    SALES,
    boss_company,
    client,
    display_token,
    sale,
    token,
)

pytestmark = pytest.mark.django_db
EV = "/api/v1/devices/sync/till-events/"


def ev(event, eid, **kw):
    return {"event": event, "client_event_id": eid, "cashier": BOSS["u"].pk, "at": "2026-11-15T10:00:00Z", **kw}


def cart(v, qty="2", price="10"):
    return [{"variant": v.pk, "quantity": qty, "unit_price": price, "tax_rate": "0", "discount_percent": "0"}]


def stock(v):
    return sum((q.quantity for q in StockQuant.objects.unscoped().filter(variant_id=v.pk)), D(0))


@pytest.fixture
def staff(boss):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    return c


def send(token, *events):
    r = client(token).post(EV, {"events": list(events)}, format="json")
    assert r.status_code == 200, r.content
    return r.json()["results"]


def test_a_held_sale_reserves_no_stock_posts_nothing_and_a_replay_holds_once(token, boss, v1, stocked):
    before, entries = stock(v1), JournalEntry.objects.unscoped().count()
    assert send(token, ev("hold", "h1", lines=cart(v1), note="back in 5 min"))[0]["status"] == "created"
    assert send(token, ev("hold", "h1", lines=cart(v1), note="back in 5 min"))[0]["status"] == "duplicate"
    assert HeldSale.objects.unscoped().count() == 1 and stock(v1) == before and JournalEntry.objects.unscoped().count() == entries
    bad = send(token, ev("hold", "h1", lines=cart(v1, qty="3")))[0]
    assert bad["status"] == "rejected" and bad["code"] == "idempotency_mismatch"
    assert send(token, ev("hold", "h2", lines=[]))[0]["status"] == "rejected"


def test_recall_keeps_the_held_prices_and_warns_unless_the_cashier_accepts_new_ones(token, boss, company, levels, policy, manager, v1, stocked):  # noqa: F811
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(12))], start=date(2026, 11, 1))
    send(token, ev("hold", "h1", lines=cart(v1, price="10")))
    r = send(token, ev("recall", "h1"))[0]
    assert r["status"] == "ok" and r["lines"][0]["unit_price"] == "10.0000"  # the held price stands
    assert r["price_warnings"] == [{"line": 1, "variant": v1.pk, "held_price": "10.0000", "current_price": "12.0000", "code": "price_changed"}]
    again = send(token, ev("recall", "h1", reprice=True))[0]  # a repeat of the recall is safe, and now the cashier accepts new prices
    assert again["lines"][0]["unit_price"] == "12.0000" and again["price_warnings"] == []


def test_a_recalled_hold_cannot_be_discarded_and_a_discarded_one_cannot_be_recalled(token, boss, v1, stocked):
    send(token, ev("hold", "a", lines=cart(v1)), ev("hold", "b", lines=cart(v1)))
    send(token, ev("recall", "a"))
    assert send(token, ev("discard", "a"))[0]["code"] == "hold_recalled"
    assert send(token, ev("discard", "b"))[0]["status"] == "created"
    assert send(token, ev("discard", "b"))[0]["status"] == "duplicate"
    assert send(token, ev("recall", "b"))[0]["code"] == "hold_discarded"
    assert send(token, ev("recall", "nope"))[0]["code"] == "hold_not_found"


def test_a_line_removed_before_payment_needs_a_reason_and_is_logged_once(token, boss, v1, stocked):
    assert send(token, ev("line_void", "l1", variant=v1.pk, quantity="2", unit_price="10", reason=""))[0]["code"] == "reason_required"
    assert send(token, ev("line_void", "l1", variant=v1.pk, quantity="2", unit_price="10", reason="Customer changed mind"))[0]["status"] == "created"
    assert send(token, ev("line_void", "l1", variant=v1.pk, quantity="2", unit_price="10", reason="Customer changed mind"))[0]["status"] == "duplicate"
    assert send(token, ev("line_void", "l1", variant=v1.pk, quantity="3", unit_price="10", reason="Customer changed mind"))[0]["code"] == "idempotency_mismatch"
    assert LineVoid.objects.unscoped().count() == 1


def test_each_reprint_is_a_numbered_copy_and_replays_do_not_add_one(token, boss, v1, stocked, till1):
    BOSS["u"] = boss
    shift = sh.open_shift(actor=boss, terminal=till1, client_shift_id="s1", opened_at=datetime(2026, 11, 15, 8, tzinfo=UTC), opening_float="0")  # noqa: F841
    r = client(token).post(SALES, {"sales": [sale("r-1", v1)]}, format="json").json()["results"][0]
    no = r["receipt_no"]
    first = send(token, ev("reprint", "p1", receipt_no=no))[0]
    second = send(token, ev("reprint", "p2", receipt_no=no))[0]
    assert (first["copy_no"], second["copy_no"]) == (1, 2)
    assert send(token, ev("reprint", "p1", receipt_no=no))[0]["status"] == "duplicate"
    assert ReceiptReprint.objects.unscoped().count() == 2
    assert send(token, ev("reprint", "p3", receipt_no="T99/000009"))[0]["code"] == "receipt_not_found"


def test_the_void_report_counts_line_voids_and_sale_voids_per_cashier(token, boss, company, v1, stocked, till1, staff):
    from apps.sales.tests.test_voids import body
    send(token, ev("line_void", "l1", variant=v1.pk, quantity="2", unit_price="10", reason="x"), ev("line_void", "l2", variant=v1.pk, quantity="1", unit_price="10", reason="y"))
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="s1", opened_at=datetime(2026, 11, 15, 8, tzinfo=UTC), opening_float="0")
    client(token).post(SALES, {"sales": [sale("v-1", v1)]}, format="json")
    assert client(token).post("/api/v1/devices/sync/void/", body(txn="v-1"), format="json").status_code == 200
    r = staff.get(f"/api/v1/sales/void-report/?company={company.pk}&from=2026-11-01&to=2026-11-30")
    assert r.status_code == 200, r.content
    row = r.json()[0]
    assert (row["cashier"], row["line_voids"], row["line_void_value"], row["sale_voids"], row["sale_void_value"]) == (boss.pk, 2, "30.0000", 1, "10.0000")
    assert staff.get(f"/api/v1/sales/void-report/?company={company.pk}&from=bad&to=2026-11-30").status_code == 400


def test_a_display_cannot_send_till_events_and_an_unenrolled_cashier_is_refused(display_token, token, boss, v1, stocked, make_user):
    assert client(display_token).post(EV, {"events": [ev("hold", "x", lines=cart(v1))]}, format="json").status_code == 403
    stranger = make_user("s@x.com")
    r = send(token, {**ev("hold", "x", lines=cart(v1)), "cashier": stranger.pk})[0]
    assert r["status"] == "rejected" and r["code"] == "cashier_not_enrolled"
