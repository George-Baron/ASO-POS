import threading

import pytest
from django.db import IntegrityError, connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rest_framework.test import APIClient

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models.appendonly import LedgerImmutable
from apps.customers.models import LoyaltyAccount, LoyaltyEntry
from apps.customers.services import customers as csvc
from apps.customers.services import loyalty

pytestmark = pytest.mark.django_db


@pytest.fixture
def cust(boss, company):
    return csvc.create_customer(actor=boss, company=company, name="Ada", phone="0803 123 4567")


def post(actor, cust, points, kind="earn", key=None, memo="", n=[0]):  # noqa: B006
    n[0] += 1
    return loyalty.post_points(actor=actor, customer=cust, points=points, kind=kind, source_type="test",
                               source_id=key or f"k{n[0]}", memo=memo)


def bal(cust):
    return LoyaltyAccount.objects.unscoped().get(customer=cust).balance


def test_earn_and_redeem_track_a_running_balance(boss, cust):
    e1, _ = post(boss, cust, 100)
    e2, _ = post(boss, cust, -30, "redeem")
    assert (e1.balance_after, e2.balance_after, bal(cust)) == (100, 70, 70)


def test_cannot_redeem_more_than_the_balance(boss, cust):
    post(boss, cust, 10)
    with pytest.raises(Conflict) as e:
        post(boss, cust, -11, "redeem")
    assert e.value.code == "insufficient_points"
    assert bal(cust) == 10 and LoyaltyEntry.objects.unscoped().count() == 1


@pytest.mark.parametrize("points,kind,code", [
    (0, "earn", "bad_points"), (5, "redeem", "wrong_sign"), (-5, "earn", "wrong_sign"), (5, "bogus", "bad_kind"),
    (5, "reversal", "bad_kind"), (5, "adjust", "memo_required"),
])
def test_invalid_entries_refused(boss, cust, points, kind, code):
    with pytest.raises(ValidationFailure) as e:
        post(boss, cust, points, kind)
    assert e.value.code == code
    assert LoyaltyEntry.objects.unscoped().count() == 0


def test_a_repeated_source_key_never_counts_twice(boss, cust):
    first, created = post(boss, cust, 50, key="sale-1")
    assert created
    for _ in range(5):
        again, created = post(boss, cust, 50, key="sale-1")
        assert not created and again.pk == first.pk
    assert bal(cust) == 50 and LoyaltyEntry.objects.unscoped().count() == 1


def test_a_repeated_source_key_with_different_content_is_refused(boss, cust):
    post(boss, cust, 50, key="sale-1")
    with pytest.raises(Conflict) as e:
        post(boss, cust, 60, key="sale-1")
    assert e.value.code == "idempotency_mismatch"
    assert bal(cust) == 50


def test_the_database_itself_refuses_a_repeated_source_key(boss, cust, company):
    e, _ = post(boss, cust, 5, key="dup")
    with pytest.raises(IntegrityError), transaction.atomic():
        LoyaltyEntry.objects.unscoped().create(company=company, account=e.account, kind="earn", points=5, balance_after=10,
                                               source_type="test", source_id="dup", created_by=boss)


def test_entries_are_append_only(boss, cust):
    e, _ = post(boss, cust, 5)
    e.points = 9
    with pytest.raises(LedgerImmutable):
        e.save()
    with pytest.raises(LedgerImmutable):
        LoyaltyEntry.objects.unscoped().filter(pk=e.pk).update(points=1)
    with connection.cursor() as c, pytest.raises(Exception, match="append-only"):
        c.execute("DELETE FROM customers_loyaltyentry")


def test_reversal_rules(boss, cust):
    e, _ = post(boss, cust, 40)
    rev = loyalty.reverse_entry(actor=boss, entry=e, reason="sale voided")
    assert rev.points == -40 and rev.kind == "reversal" and rev.reverses_id == e.pk and bal(cust) == 0
    with pytest.raises(Conflict) as c:
        loyalty.reverse_entry(actor=boss, entry=e, reason="again")
    assert c.value.code == "already_reversed"
    with pytest.raises(Conflict) as c:
        loyalty.reverse_entry(actor=boss, entry=rev, reason="undo undo")
    assert c.value.code == "cannot_reverse_reversal"
    with pytest.raises(ValidationFailure):
        loyalty.reverse_entry(actor=boss, entry=post(boss, cust, 5)[0], reason=" ")


def test_cannot_reverse_an_earn_whose_points_are_already_spent(boss, cust):
    e, _ = post(boss, cust, 40)
    post(boss, cust, -30, "redeem")
    with pytest.raises(Conflict) as c:
        loyalty.reverse_entry(actor=boss, entry=e, reason="void")
    assert c.value.code == "insufficient_points"


def test_permission_is_required(make_user, cust):
    with pytest.raises(PermissionFailure):
        post(make_user("n@x.com"), cust, 5)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=st.lists(st.integers(min_value=-60, max_value=60).filter(lambda x: x != 0), min_size=1, max_size=25))
def test_balance_equals_the_sum_of_entries_and_never_goes_negative(boss, company, ops):
    with transaction.atomic():
        sid = transaction.savepoint()
        c = csvc.create_customer(actor=boss, company=company, name="P", phone="")
        for i, p in enumerate(ops):
            try:
                loyalty.post_points(actor=boss, customer=c, points=p, kind="earn" if p > 0 else "redeem", source_type="prop",
                                    source_id=f"{i}")
            except Conflict:
                pass
        entries = list(LoyaltyEntry.objects.unscoped().filter(account__customer=c).order_by("id"))
        total = sum(e.points for e in entries)
        assert bal(c) == total >= 0
        assert all(e.balance_after >= 0 for e in entries)
        assert not loyalty.verify_balances(company.pk)
        transaction.savepoint_rollback(sid)


@pytest.mark.django_db(transaction=True)
def test_concurrent_same_key_makes_one_entry_and_concurrent_redeems_cannot_overspend(boss, cust):
    post(boss, cust, 5, key="seed")
    results, errors = [], []

    def run(fn):
        try:
            fn()
        except Conflict as e:
            errors.append(e.code)
        finally:
            connection.close()

    def same():
        results.append(loyalty.post_points(actor=boss, customer=cust, points=3, kind="earn", source_type="r", source_id="same"))

    ts = [threading.Thread(target=run, args=(same,)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len({r[0].pk for r in results}) == 1 and sum(1 for r in results if r[1]) == 1 and bal(cust) == 8

    spent = []

    def spend(i):
        spent.append(loyalty.post_points(actor=boss, customer=cust, points=-1, kind="redeem", source_type="s", source_id=f"s{i}"))

    ts = [threading.Thread(target=run, args=(lambda i=i: spend(i),)) for i in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(spent) == 8 and errors.count("insufficient_points") == 4 and bal(cust) == 0


def test_loyalty_api(boss, cust):
    c = APIClient()
    c.force_authenticate(boss)
    r = c.post(f"/api/v1/customers/customers/{cust.pk}/loyalty-adjust/", {"points": 25, "memo": "welcome", "key": "w1"}, format="json")
    assert r.status_code == 201 and r.json()["balance_after"] == 25
    again = c.post(f"/api/v1/customers/customers/{cust.pk}/loyalty-adjust/", {"points": 25, "memo": "welcome", "key": "w1"}, format="json")
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"]
    bad = c.post(f"/api/v1/customers/customers/{cust.pk}/loyalty-adjust/", {"points": -99, "memo": "x", "key": "w2"}, format="json")
    assert bad.status_code == 409 and bad.json()["code"] == "insufficient_points"
    ledger = c.get(f"/api/v1/customers/customers/{cust.pk}/loyalty/").json()
    assert [e["points"] for e in ledger["results"]] == [25]
