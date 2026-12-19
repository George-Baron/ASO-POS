# ruff: noqa: F811
"""A till sale that names a customer earns loyalty points once; a void takes them back; the till can download customers."""

from datetime import UTC, datetime

import pytest

from apps.customers.models import LoyaltyAccount, LoyaltyEntry
from apps.customers.services import customers as csvc
from apps.customers.services import loyalty_rule as rule
from apps.sales.services import shifts as sh
from apps.sales.tests.conftest import D, accounts, stocked, till1, till2  # noqa: F401
from apps.sales.tests.test_sync import BOSS, boss_company, client, display_token, sale, token  # noqa: F401

pytestmark = pytest.mark.django_db
SALES, VOID, DOWNLOAD = "/api/v1/devices/sync/sales/", "/api/v1/devices/sync/void/", "/api/v1/devices/sync/customers/"


@pytest.fixture
def ada(boss, company):
    return csvc.create_customer(actor=boss, company=company, name="Ada", phone="0803 123 4567")


@pytest.fixture
def shift(boss, till1):
    return sh.open_shift(actor=boss, terminal=till1, client_shift_id="s1", opened_at=datetime(2026, 11, 15, 8, 0, tzinfo=UTC), opening_float="0")[0]


def points(c):
    return LoyaltyAccount.objects.unscoped().get(customer=c).balance


def send(token, txn, v, customer=None, **kw):
    s = sale(txn, v, **kw)
    if customer is not None:
        s["customer"] = customer.pk
    r = client(token).post(SALES, {"sales": [s]}, format="json")
    assert r.status_code == 200 and r.json()["results"][0]["status"] in {"created", "duplicate"}, r.content
    return r


def test_points_are_whole_steps_only():
    assert rule.points_for("2050", 1, "100") == 20
    assert rule.points_for("99.9999", 5, "100") == 0
    assert rule.points_for("250", 3, "100") == 6
    assert rule.points_for("500", 0, "0") == 0


def test_nothing_is_earned_until_a_company_sets_a_rule(token, v1, stocked, ada, shift):
    send(token, "o-1", v1, ada, price="10", paid="10")
    assert points(ada) == 0 and LoyaltyEntry.objects.unscoped().count() == 0


def test_a_sale_earns_points_once_even_when_sent_twice(token, boss, company, v1, stocked, ada, shift):
    rule.set_rule(actor=boss, company=company, earn_points=2, per_amount="10")
    send(token, "o-1", v1, ada, qty="3", price="10", paid="30")
    send(token, "o-1", v1, ada, qty="3", price="10", paid="30")  # a replay
    assert points(ada) == 6
    e = LoyaltyEntry.objects.unscoped().get()
    assert (e.kind, e.source_type, e.points) == ("earn", "sale", 6)


def test_a_sale_with_no_customer_or_an_unknown_one_earns_nothing_and_still_succeeds(token, boss, company, v1, stocked, ada, shift):
    rule.set_rule(actor=boss, company=company, earn_points=1, per_amount="1")
    send(token, "o-1", v1, price="10", paid="10")
    s = sale("o-2", v1)
    s["customer"] = 987654
    assert client(token).post(SALES, {"sales": [s]}, format="json").json()["results"][0]["status"] == "created"
    assert LoyaltyEntry.objects.unscoped().count() == 0


def test_a_customer_of_another_company_earns_nothing(token, boss, company, v1, stocked, shift, other_company):
    from apps.customers.models import Customer
    stranger = Customer.objects.unscoped().create(company=other_company, name="Zed", phone="0803 999 1111", phone_normalised="+2348039991111", created_by=boss)
    LoyaltyAccount.objects.unscoped().create(company=other_company, customer=stranger)
    rule.set_rule(actor=boss, company=company, earn_points=1, per_amount="1")
    send(token, "o-1", v1, stranger, price="10", paid="10")
    assert points(stranger) == 0


def test_voiding_the_sale_takes_the_points_back(token, boss, company, v1, stocked, ada, shift):
    rule.set_rule(actor=boss, company=company, earn_points=1, per_amount="1")
    send(token, "o-1", v1, ada, price="10", paid="10")
    assert points(ada) == 10
    r = client(token).post(VOID, {"client_txn_id": "o-1", "cashier": BOSS["u"].pk, "manager": BOSS["u"].pk, "pin": "739152", "reason": "oops", "client_key": "k"}, format="json")
    assert r.status_code == 200, r.content
    assert points(ada) == 0
    assert sorted(LoyaltyEntry.objects.unscoped().values_list("kind", flat=True)) == ["earn", "reversal"]


def test_the_rule_needs_the_right_permission_and_sensible_numbers(boss, company, make_user, grant, roles):
    plain = make_user("plain2@example.com")
    from apps.core.exceptions import PermissionFailure, ValidationFailure
    with pytest.raises(PermissionFailure):
        rule.set_rule(actor=plain, company=company, earn_points=1, per_amount="1")
    with pytest.raises(ValidationFailure):
        rule.set_rule(actor=boss, company=company, earn_points=5, per_amount="0")
    with pytest.raises(ValidationFailure):
        rule.set_rule(actor=boss, company=company, earn_points=-1, per_amount="1")
    assert rule.set_rule(actor=boss, company=company, earn_points=0, per_amount="55") == {"earn_points": 0, "per_amount": "0.0000"}


def test_the_till_downloads_customers_with_a_phone_and_the_rule(token, boss, company, ada, display_token):
    csvc.create_customer(actor=boss, company=company, name="No Phone")
    rule.set_rule(actor=boss, company=company, earn_points=1, per_amount="100")
    body = client(token).get(DOWNLOAD).json()
    assert body["rule"] == {"earn_points": 1, "per_amount": "100.0000", "value_per_point": "0", "offline_daily_cap": 0}  # redemption stays off until the company sets it
    assert [c["name"] for c in body["customers"]] == ["Ada"] and body["customers"][0]["phone"] == "+2348031234567"
    assert client(display_token).get(DOWNLOAD).status_code == 200  # a display may read, like the catalogue
