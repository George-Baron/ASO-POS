"""Till shifts: opening float, counted drawer, expected cash and variance."""

from datetime import UTC, datetime

import pytest
from rest_framework.test import APIClient

from apps.core.exceptions import ValidationFailure
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy  # noqa: F401
from apps.sales.models import Shift
from apps.sales.services import cashiers
from apps.sales.services import devices as dev
from apps.sales.services import shifts as sh
from apps.sales.tests.conftest import D, L, P, accounts, sell, stocked, till1, till2  # noqa: F401
from apps.sales.tests.test_sync import BOSS, boss_company, client, display_token  # noqa: F401

pytestmark = pytest.mark.django_db
URL = "/api/v1/devices/sync/shifts/"
T = lambda h, m=0: datetime(2026, 11, 15, h, m, tzinfo=UTC)  # noqa: E731


@pytest.fixture
def token(boss, till1, accounts, period):  # noqa: F811
    BOSS["u"] = boss
    cashiers.set_pin(actor=boss, company=boss_company(boss), user=boss, pin="739152")
    return dev.register_device(actor=boss, terminal=till1, kind="terminal", name="Tablet")[1]


def ev(event, sid="s1", at="2026-11-15T08:00:00Z", **kw):
    return {"event": event, "client_shift_id": sid, "cashier": BOSS["u"].pk, "at": at, **kw}


def test_open_then_close_computes_expected_and_variance(boss, till1, sell, v1):  # noqa: F811
    s, created = sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    assert created and s.closed_at is None
    sell(till1, [L(v1, 2, 10)], [P("cash", 20)], txn="t1", sold_at=T(9))
    sell(till1, [L(v1, 1, 10)], [P("card", 10)], txn="t2", sold_at=T(10))  # card is not in the drawer
    sell(till1, [L(v1, 1, 10)], [P("cash", 10)], txn="t3", sold_at=T(20))  # after close: not counted
    c, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="65", note="short")
    assert (c.expected_cash, c.counted_cash, c.variance) == (D(70), D(65), D(-5))


def test_replays_are_idempotent_and_mismatches_refused(boss, till1):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    _, again = sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    assert again is False
    with pytest.raises(Exception) as e:
        sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="60")
    assert e.value.code == "idempotency_mismatch"
    sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="50")
    _, again = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="50")
    assert again is False
    with pytest.raises(Exception) as e:
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="49")
    assert e.value.code == "already_closed"


def test_one_open_shift_per_till_and_validation(boss, till1, till2):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="0")
    with pytest.raises(Exception) as e:
        sh.open_shift(actor=boss, terminal=till1, client_shift_id="b", opened_at=T(9), opening_float="0")
    assert e.value.code == "shift_already_open"
    sh.open_shift(actor=boss, terminal=till2, client_shift_id="a", opened_at=T(8), opening_float="0")  # another till is fine
    for kw in ({"opening_float": "-1"}, {"opening_float": "1.00001"}, {"opening_float": "x"}):
        with pytest.raises(ValidationFailure):
            sh.open_shift(actor=boss, terminal=till2, client_shift_id="z", opened_at=T(8), **kw)
    with pytest.raises(ValidationFailure):
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(7), counted_cash="0")
    with pytest.raises(ValidationFailure):
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="nope", closed_at=T(9), counted_cash="0")


def test_device_batch_in_order_with_per_event_results(token, till1):  # noqa: F811
    c = client(token)
    r = c.post(URL, {"events": [ev("open", opening_float="20.0000"), ev("close", at="2026-11-15T17:00:00Z", counted_cash="20"),
                                ev("close", sid="ghost", counted_cash="1")]}, format="json").json()["results"]
    assert [x["status"] for x in r] == ["created", "created", "rejected"]
    assert r[1]["variance"] == "0.0000" and r[2]["code"] == "shift_not_found"
    again = c.post(URL, {"events": [ev("open", opening_float="20")]}, format="json").json()["results"]
    assert again[0]["status"] == "duplicate"
    assert Shift.objects.unscoped().count() == 1


def test_device_batch_rejects_bad_input_and_unenrolled_cashier(token, till1, display_token):  # noqa: F811
    c = client(token)
    assert c.post(URL, {"events": [ev("open")]}, format="json").status_code == 400  # float missing
    bad = {**ev("open", opening_float="1"), "cashier": 99999}
    assert c.post(URL, {"events": [bad]}, format="json").json()["results"][0]["code"] == "cashier_not_enrolled"
    assert client(display_token).post(URL, {"events": [ev("open", opening_float="1")]}, format="json").status_code == 403
    assert APIClient().post(URL, {"events": []}, format="json").status_code in (401, 403)


def test_staff_report_needs_permission_and_shows_live_expected(boss, till1, sell, v1):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="10")
    sell(till1, [L(v1, 1, 10)], [P("cash", 10)], txn="t1", sold_at=T(9))
    c = APIClient()
    c.force_authenticate(boss)
    rows = c.get("/api/v1/sales/shifts/?status=open").json()
    rows = rows["results"] if isinstance(rows, dict) else rows
    assert rows[0]["status"] == "open" and rows[0]["expected_now"] == "20.0000" and rows[0]["expected_cash"] is None
