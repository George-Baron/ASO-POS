# ruff: noqa: F811
"""Redeeming loyalty points at the till: a negative ledger entry, paid as 'points', capped per terminal per day, refused unless the company set the rules."""

from datetime import UTC, datetime

import pytest

from apps.accounting.models import Account, JournalEntry, JournalLine
from apps.customers.models import LoyaltyAccount, LoyaltyEntry
from apps.customers.services import customers as csvc
from apps.customers.services import loyalty
from apps.sales.models import RejectedSale, Sale, SalePayment
from apps.sales.services import setup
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
VOID = "/api/v1/devices/sync/void/"


@pytest.fixture
def ada(boss, company):
    c = csvc.create_customer(actor=boss, company=company, name="Ada", phone="0803 123 4567")
    loyalty.post_points(actor=boss, customer=c, points=500, kind="adjust", source_type="seed", source_id="s", memo="opening balance")
    return c


@pytest.fixture
def rules(boss, company, accounts, coa):
    liability = Account.objects.unscoped().create(company=company, code="2200", name="Loyalty points owed", type="liability", parent=coa["2000"], is_postable=True)
    setup.set_optional_account(actor=boss, company=company, role="loyalty_liability", account=liability)
    setup.set_till_rules(actor=boss, company=company, loyalty_value_per_point="0.5", loyalty_offline_daily_cap=100)
    return liability


@pytest.fixture
def shift(boss, till1):
    return sh.open_shift(actor=boss, terminal=till1, client_shift_id="s1", opened_at=datetime(2026, 11, 15, 8, 0, tzinfo=UTC), opening_float="0")[0]


def balance(c):
    return LoyaltyAccount.objects.unscoped().get(customer=c).balance


def post(token, txn, v, ada, points, paid, qty="1", price="10", **kw):
    s = sale(txn, v, qty=qty, price=price, paid=paid, **kw)
    s["customer"] = ada.pk
    s["redeem_points"] = points
    if paid == "0":
        s["payments"] = []
    return client(token).post(SALES, {"sales": [s]}, format="json").json()["results"][0]


def test_points_pay_part_of_a_sale_as_a_negative_ledger_entry_and_the_rest_is_cash(token, boss, v1, stocked, ada, rules, shift):
    r = post(token, "p-1", v1, ada, 8, "6")  # 8 points x 0.5 = 4; 10 - 4 = 6 in cash
    assert r["status"] == "created", r
    sale_ = Sale.objects.unscoped().get(client_txn_id="p-1")
    assert sale_.redeemed_points == 8 and balance(ada) == 492
    e = LoyaltyEntry.objects.unscoped().get(source_type="sale_redeem", source_id=str(sale_.pk))
    assert (e.kind, e.points) == ("redeem", -8)
    pays = {p.method: p.amount for p in SalePayment.objects.unscoped().filter(sale=sale_)}
    assert pays == {"cash": D(6), "points": D(4)}
    j = JournalEntry.objects.unscoped().get(source_type="sale", source_id=str(sale_.pk))
    got = sorted((x.account.code, x.debit, x.credit) for x in JournalLine.objects.unscoped().filter(entry=j).select_related("account") if x.account.code in {"1100", "2200"})
    assert got == [("1100", D(6), D(0)), ("2200", D(4), D(0))]


def test_a_sale_can_be_paid_wholly_in_points(token, v1, stocked, ada, rules, shift, boss):
    assert post(token, "p-2", v1, ada, 20, "0")["status"] == "created"  # 20 x 0.5 = 10
    assert balance(ada) == 480


def test_a_replay_spends_the_points_once(token, v1, stocked, ada, rules, shift, boss):
    assert post(token, "p-3", v1, ada, 8, "6")["status"] == "created"
    assert post(token, "p-3", v1, ada, 8, "6")["status"] == "duplicate"
    assert balance(ada) == 492 and LoyaltyEntry.objects.unscoped().filter(kind="redeem").count() == 1


def test_a_different_point_count_under_the_same_id_is_a_mismatch(token, v1, stocked, ada, rules, shift, boss):
    post(token, "p-4", v1, ada, 8, "6")
    r = post(token, "p-4", v1, ada, 10, "5")
    assert r["status"] == "rejected" and r["code"] == "idempotency_mismatch"


def test_above_the_daily_cap_for_the_till_is_refused_at_sync_and_nothing_is_spent(token, v1, stocked, ada, rules, shift, boss):
    assert post(token, "c-1", v1, ada, 60, "0", qty="3", price="10", at="2026-11-15T10:00:00Z")["status"] == "created"
    # 60 points = 30 = 3 x 10, fine; the next 50 would take the day to 110, over the cap of 100
    r = post(token, "c-2", v1, ada, 50, "0", qty="2.5", price="10", at="2026-11-15T11:00:00Z")
    assert r["status"] == "rejected" and r["code"] == "redemption_cap_exceeded"
    assert balance(ada) == 440
    assert RejectedSale.objects.unscoped().filter(client_txn_id="c-2", code="redemption_cap_exceeded").exists()
    nxt = post(token, "c-3", v1, ada, 100, "0", qty="5", price="10", at="2026-11-16T11:00:00Z")  # a new day starts again at zero
    assert nxt["status"] == "created"


def test_redemption_is_off_until_the_company_sets_a_point_value_and_a_cap(token, boss, company, v1, stocked, ada, accounts, shift):
    r = post(token, "o-1", v1, ada, 8, "6")
    assert r["status"] == "rejected" and r["code"] == "redemption_not_enabled"
    setup.set_till_rules(actor=boss, company=company, loyalty_value_per_point="0.5", loyalty_offline_daily_cap=0)
    assert post(token, "o-2", v1, ada, 8, "6")["code"] in {"loyalty_account_missing", "redemption_cap_exceeded"}


def test_more_points_than_the_customer_has_refuses_the_whole_sale(token, v1, stocked, ada, rules, shift, boss):
    loyalty.post_points(actor=boss, customer=ada, points=-495, kind="adjust", source_type="x", source_id="x", memo="spent elsewhere")
    r = post(token, "n-1", v1, ada, 8, "6")
    assert r["status"] == "rejected" and r["code"] == "insufficient_points"
    assert not Sale.objects.unscoped().filter(client_txn_id="n-1").exists()  # no sale, no stock out, no journal
    assert balance(ada) == 5


def test_points_need_a_customer_and_must_not_exceed_what_they_pay_for(token, v1, stocked, ada, rules, shift, boss):
    s = sale("m-1", v1, paid="6")
    s["redeem_points"] = 8
    r = client(token).post(SALES, {"sales": [s]}, format="json").json()["results"][0]
    assert r["code"] == "customer_required"
    assert post(token, "m-2", v1, ada, 8, "10")["code"] == "payment_mismatch"  # 4 of points + 10 cash is more than the 10 owed


def test_voiding_a_sale_gives_the_points_back(token, boss, v1, stocked, ada, rules, shift):
    from apps.sales.tests.test_voids import body
    assert post(token, "v-1", v1, ada, 8, "6")["status"] == "created" and balance(ada) == 492
    r = client(token).post(VOID, body(txn="v-1"), format="json")
    assert r.status_code == 200, r.content
    assert balance(ada) == 500
