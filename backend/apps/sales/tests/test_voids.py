# ruff: noqa: F811
"""Voiding a sent sale at the till: manager PIN, same shift, full reversal of stock and ledger."""

from datetime import UTC, datetime

import pytest

from apps.accounting.selectors.reports import trial_balance
from apps.core.models import Role
from apps.inventory.models import StockQuant
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy  # noqa: F401
from apps.sales.models import SaleVoid
from apps.sales.services import cashiers
from apps.sales.services import shifts as sh
from apps.sales.tests.conftest import D, L, P, accounts, sell, stocked, till1, till2  # noqa: F401
from apps.sales.tests.test_sync import BOSS, boss_company, client, display_token, sale, token  # noqa: F401

pytestmark = pytest.mark.django_db
SALES, VOID = "/api/v1/devices/sync/sales/", "/api/v1/devices/sync/void/"


def on_hand(v):
    return sum((q.quantity for q in StockQuant.objects.unscoped().filter(variant_id=v.pk)), D(0))


def body(txn="o-1", pin="739152", manager=None, key="k1", reason="Wrong item rung up"):
    return {"client_txn_id": txn, "cashier": BOSS["u"].pk, "manager": (manager or BOSS["u"]).pk, "pin": pin, "reason": reason, "client_key": key}


@pytest.fixture
def open_shift(boss, till1):  # noqa: F811
    return sh.open_shift(actor=boss, terminal=till1, client_shift_id="s1", opened_at=datetime(2026, 11, 15, 8, 0, tzinfo=UTC), opening_float="0")[0]


@pytest.fixture
def sent(token, boss, v1, stocked, open_shift, till1):  # noqa: F811
    r = client(token).post(SALES, {"sales": [sale("o-1", v1, "2", price="10", paid="20")]}, format="json")
    assert r.status_code == 200 and r.json()["results"][0]["status"] == "created"
    return token


def balances(company, user):
    return {r["code"]: (r["debit"], r["credit"]) for r in trial_balance(user, company.pk)["rows"]}


def test_void_puts_stock_back_and_reverses_the_ledger_exactly(sent, boss, company, v1):
    assert on_hand(v1) == D(8)
    r = client(sent).post(VOID, body(), format="json")
    assert r.status_code == 200, r.content
    assert r.json()["reference"].startswith("VOID") and r.json()["total"] == "20.0000"
    assert on_hand(v1) == D(10)
    tb = trial_balance(boss, company.pk)
    assert tb["total_debit"] == tb["total_credit"]
    net = {row["code"]: row["balance"] for row in tb["rows"]}
    assert net["1100"] == D(0) and net["4100"] == D(0) and net["5100"] == D(0)  # cash, revenue and cost of sales all back to nil
    v = SaleVoid.objects.unscoped().get()
    assert v.authorised_by_id == boss.pk and v.cash_amount == D(20) and v.cost_total == D(12)


def test_replaying_the_same_void_changes_nothing_and_a_second_key_is_refused(sent, v1):
    c = client(sent)
    assert c.post(VOID, body(), format="json").json()["replayed"] is False
    again = c.post(VOID, body(), format="json")
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert SaleVoid.objects.unscoped().count() == 1 and on_hand(v1) == D(10)
    other = c.post(VOID, body(key="k2"), format="json")
    assert other.status_code == 409 and other.json()["code"] == "already_voided"


def test_wrong_pin_unknown_manager_and_a_person_without_the_void_permission_all_look_the_same(sent, company, make_user, grant, boss):
    role = Role.objects.create(name="CashierOnly", permissions=["sales.sale.create"])
    plain = make_user("plain@example.com")
    grant(plain, role, company)
    cashiers.set_pin(actor=boss, company=company, user=plain, pin="111222")
    c = client(sent)
    bad = [c.post(VOID, body(pin="000000"), format="json"), c.post(VOID, body(manager=plain, pin="111222"), format="json"),
           c.post(VOID, {**body(), "manager": 999999}, format="json")]
    assert [x.status_code for x in bad] == [400, 400, 400]
    assert {x.json()["code"] for x in bad} == {"invalid_pin"} and len({x.json()["detail"] for x in bad}) == 1
    assert SaleVoid.objects.unscoped().count() == 0


def test_a_reason_is_required_and_an_unsent_sale_cannot_be_voided(sent):
    c = client(sent)
    assert c.post(VOID, body(reason="  "), format="json").json()["code"] == "invalid"
    assert c.post(VOID, body(txn="never-sent"), format="json").json()["code"] == "sale_not_found"


def test_a_sale_from_a_closed_shift_cannot_be_voided(sent, boss, till1, open_shift):
    sh.close_shift(actor=boss, terminal=till1, client_shift_id="s1", closed_at=datetime(2026, 11, 15, 18, 0, tzinfo=UTC), counted_cash="20")
    r = client(sent).post(VOID, body(), format="json")
    assert r.status_code == 409 and r.json()["code"] == "shift_closed"


def test_a_voided_sale_cannot_be_refunded_and_the_drawer_expects_the_cash_back(sent, boss, till1, open_shift):
    from apps.core.exceptions import Conflict
    from apps.sales.models import Sale
    from apps.sales.services import returns as ret
    client(sent).post(VOID, body(), format="json")
    s = Sale.objects.unscoped().get()
    line = s.lines.unscoped().get()
    with pytest.raises(Conflict) as e:
        ret.create_return(actor=boss, sale=s, client_key="r1", reason="x", refund_method="cash", lines=[ret.ReturnLineIn(line.pk, D(1))])
    assert e.value.code == "sale_voided"
    closed, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="s1", closed_at=datetime.now(UTC), counted_cash="0")
    assert closed.expected_cash == D(0) and closed.variance == D(0)


def test_a_display_cannot_void(display_token, sent):
    assert client(display_token).post(VOID, body(), format="json").status_code == 403
