"""Cashier PINs: enrolment, lockout, the offline roster, and the rule that only enrolled cashiers can be named on a synced sale."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent
from apps.sales.models import CashierPin
from apps.sales.services import cashiers as cs
from apps.sales.services import devices as dev
from apps.sales.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db


def device_client(token):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Device {token}")
    return c


@pytest.fixture
def till_token(boss, till1):
    d, t = dev.register_device(actor=boss, terminal=till1, kind="terminal", name="Tablet")
    return d, t


@pytest.mark.parametrize("pin", ["", "123", "123456789", "12a4", "1111", "0000", "1234", "4321", "12 34", None])
def test_weak_or_malformed_pins_are_refused(boss, company, pin):
    with pytest.raises(ValidationFailure) as e:
        cs.set_pin(actor=boss, company=company, user=boss, pin=pin)
    assert e.value.code == "bad_pin"
    assert not CashierPin.objects.unscoped().exists()


def test_setting_a_pin_stores_only_a_hash_and_audits_without_it(boss, company):
    cs.set_pin(actor=boss, company=company, user=boss, pin="739152")
    row = CashierPin.objects.unscoped().get(user=boss)
    assert "739152" not in row.pin_hash and "$" in row.pin_hash
    assert not any("739152" in str(e.after) + str(e.extra) for e in AuditEvent.objects.unscoped().all())
    assert AuditEvent.objects.unscoped().filter(action="sales.cashier_pin.set").count() == 1


def test_only_device_managers_can_set_a_pin(make_user, company, boss):
    nobody = make_user("n@x.com")
    with pytest.raises(PermissionFailure):
        cs.set_pin(actor=nobody, company=company, user=boss, pin="739152")


def test_resetting_replaces_the_pin_and_clears_a_lock(boss, company):
    cs.set_pin(actor=boss, company=company, user=boss, pin="739152")
    for _ in range(cs.MAX_FAILURES):
        assert cs.verify_pin(company.pk, boss.pk, "000000") is False
    with pytest.raises(Conflict):
        cs.verify_pin(company.pk, boss.pk, "739152")
    cs.set_pin(actor=boss, company=company, user=boss, pin="918273")
    assert cs.verify_pin(company.pk, boss.pk, "918273") is True and cs.verify_pin(company.pk, boss.pk, "739152") is False


def test_five_wrong_pins_lock_the_cashier_even_against_the_right_pin_until_the_lock_expires(boss, company):
    cs.set_pin(actor=boss, company=company, user=boss, pin="739152")
    for _ in range(cs.MAX_FAILURES - 1):
        assert cs.verify_pin(company.pk, boss.pk, "111222") is False
    assert cs.verify_pin(company.pk, boss.pk, "739152") is True  # a success resets the count
    for _ in range(cs.MAX_FAILURES):
        cs.verify_pin(company.pk, boss.pk, "111222")
    with pytest.raises(Conflict) as e:
        cs.verify_pin(company.pk, boss.pk, "739152")
    assert e.value.code == "pin_locked"
    CashierPin.objects.unscoped().filter(user=boss).update(locked_until=timezone.now() - timedelta(seconds=1))
    assert cs.verify_pin(company.pk, boss.pk, "739152") is True


def test_a_user_without_a_pin_never_verifies(boss, company):
    assert cs.verify_pin(company.pk, boss.pk, "739152") is False


def test_the_roster_lists_only_enrolled_active_cashiers_allowed_to_sell_at_the_tills_branch(
        boss, company, till_token, make_user, grant, till1):
    d, _ = till_token
    other = make_user("c2@x.com", full_name="Chi")
    nobody = make_user("c3@x.com")
    cs.set_pin(actor=boss, company=company, user=boss, pin="739152")
    cs.set_pin(actor=boss, company=company, user=nobody, pin="918273")  # enrolled but may not sell
    r = cs.roster(dev.DeviceCredential(device=d, token_id=0))
    assert [x["id"] for x in r["cashiers"]] == [boss.pk] and r["cashiers"][0]["pin_hash"].startswith("pbkdf2_sha256$")
    assert other.pk not in [x["id"] for x in r["cashiers"]]
    assert timedelta(days=6, hours=23) < r["valid_until"] - timezone.now() <= timedelta(days=7)


def test_http_enrolment_roster_and_login(boss, company, till_token):
    s = APIClient()
    s.force_authenticate(boss)
    r = s.post("/api/v1/sales/cashiers/set-pin/", {"company": company.pk, "user": boss.pk, "pin": "739152"}, format="json")
    assert r.status_code == 200 and "pin" not in r.json() and "pin_hash" not in r.json()
    listing = s.get(f"/api/v1/sales/cashiers/?company={company.pk}").json()
    assert [x["user"] for x in listing] == [boss.pk] and "pin_hash" not in listing[0]
    c = device_client(till_token[1])
    roster = c.get("/api/v1/devices/sync/cashiers/").json()
    assert [x["id"] for x in roster["cashiers"]] == [boss.pk]
    ok = c.post("/api/v1/devices/sync/cashier-login/", {"cashier": boss.pk, "pin": "739152"}, format="json")
    assert ok.status_code == 200 and ok.json()["cashier"]["id"] == boss.pk
    bad = c.post("/api/v1/devices/sync/cashier-login/", {"cashier": boss.pk, "pin": "000000"}, format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_pin"
    for _ in range(cs.MAX_FAILURES):
        c.post("/api/v1/devices/sync/cashier-login/", {"cashier": boss.pk, "pin": "000000"}, format="json")
    locked = c.post("/api/v1/devices/sync/cashier-login/", {"cashier": boss.pk, "pin": "739152"}, format="json")
    assert locked.status_code == 409 and locked.json()["code"] == "pin_locked"


def test_login_gives_nothing_away_about_unknown_or_unenrolled_users(boss, company, till_token):
    c = device_client(till_token[1])
    a = c.post("/api/v1/devices/sync/cashier-login/", {"cashier": 999999, "pin": "739152"}, format="json")
    b = c.post("/api/v1/devices/sync/cashier-login/", {"cashier": boss.pk, "pin": "739152"}, format="json")
    assert (a.status_code, a.json()["code"]) == (b.status_code, b.json()["code"]) == (400, "invalid_pin")


def test_a_display_token_cannot_log_a_cashier_in_or_read_the_roster(boss, till1, company):
    _, t = dev.register_device(actor=boss, terminal=till1, kind="display", name="Screen")
    c = device_client(t)
    assert c.post("/api/v1/devices/sync/cashier-login/", {"cashier": boss.pk, "pin": "739152"}, format="json").status_code == 403
    assert c.get("/api/v1/devices/sync/cashiers/").status_code == 403


def test_removing_a_pin_takes_the_cashier_off_the_roster(boss, company, till_token):
    cs.set_pin(actor=boss, company=company, user=boss, pin="739152")
    cs.remove_pin(actor=boss, company=company, user=boss)
    assert cs.roster(dev.DeviceCredential(device=till_token[0], token_id=0))["cashiers"] == []
    assert AuditEvent.objects.unscoped().filter(action="sales.cashier_pin.removed").count() == 1
