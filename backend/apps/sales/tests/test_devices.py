"""Device registry: registered tills and displays, hashed revocable tokens, read-only display tokens."""

from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent, Role
from apps.sales.models import Device, DeviceToken
from apps.sales.services import devices as dev
from apps.sales.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db


def client(token=None, scheme="Device"):
    c = APIClient()
    if token:
        c.credentials(HTTP_AUTHORIZATION=f"{scheme} {token}")
    return c


@pytest.fixture
def till_device(boss, till1):
    return dev.register_device(actor=boss, terminal=till1, kind="terminal", name="Front till tablet")


@pytest.fixture
def display_device(boss, till1):  # noqa: F811
    return dev.register_device(actor=boss, terminal=till1, kind="display", name="Customer screen")


def test_registering_returns_the_token_once_and_stores_only_a_hash(boss, till1):
    d, token = dev.register_device(actor=boss, terminal=till1, kind="terminal", name="Tablet", serial="SN-1")
    assert token.startswith("aso_dev_") and len(token) > 40
    assert d.branch_id == till1.branch_id and d.company_id == till1.company_id and d.registered_by_id == boss.pk
    t = DeviceToken.objects.unscoped().get(device=d)
    assert t.token_hash != token and token.startswith(t.prefix) and len(t.token_hash) == 64
    # the plaintext is nowhere in the database or the audit trail
    with connection.cursor() as c:
        for table in ("sales_devicetoken", "sales_device"):
            c.execute(f"SELECT row_to_json(x)::text FROM {table} x")
            assert not any(token in r[0] for r in c.fetchall())
    assert not any(token in str(e.extra) + str(e.after) for e in AuditEvent.objects.unscoped().all())
    assert AuditEvent.objects.unscoped().filter(action="sales.device.registered").count() == 1


def test_a_valid_token_identifies_the_device(till_device, till1):
    d, token = till_device
    r = client(token).get("/api/v1/devices/me/")
    assert r.status_code == 200
    body = r.json()
    assert (body["id"], body["kind"], body["terminal_code"], body["branch"]) == (d.pk, "terminal", "T01", till1.branch_id)
    assert Device.objects.unscoped().get(pk=d.pk).last_seen_at is not None
    assert DeviceToken.objects.unscoped().get(device=d).last_used_at is not None


@pytest.mark.parametrize("header", [None, "Device", "Device nonsense", "Device aso_dev_" + "x" * 43, "Bearer abc", "Token abc"])
def test_missing_or_bad_tokens_are_refused(header):
    c = APIClient()
    if header:
        c.credentials(HTTP_AUTHORIZATION=header)
    assert c.get("/api/v1/devices/me/").status_code in (401, 403)


def test_revoking_a_device_rejects_its_token_immediately(boss, till_device):
    d, token = till_device
    assert client(token).get("/api/v1/devices/me/").status_code == 200
    dev.revoke_device(actor=boss, device=d, reason="tablet lost")
    assert client(token).get("/api/v1/devices/me/").status_code == 401
    assert Device.objects.unscoped().get(pk=d.pk).revoke_reason == "tablet lost"
    with pytest.raises(Conflict) as e:
        dev.rotate_token(actor=boss, device=d)
    assert e.value.code == "device_revoked"
    with pytest.raises(Conflict):
        dev.revoke_device(actor=boss, device=d, reason="again")


def test_revoking_needs_a_reason(boss, till_device):
    with pytest.raises(ValidationFailure) as e:
        dev.revoke_device(actor=boss, device=till_device[0], reason=" ")
    assert e.value.code == "reason_required"


def test_rotating_replaces_the_token_without_re_registering(boss, till_device):
    d, old = till_device
    new = dev.rotate_token(actor=boss, device=d)
    assert new != old
    assert client(old).get("/api/v1/devices/me/").status_code == 401
    assert client(new).get("/api/v1/devices/me/").status_code == 200
    assert DeviceToken.objects.unscoped().filter(device=d, revoked_at__isnull=True).count() == 1
    assert DeviceToken.objects.unscoped().filter(device=d).count() == 2


def test_expired_tokens_are_refused(boss, till1):
    d, token = dev.register_device(actor=boss, terminal=till1, kind="terminal", name="Temp",
                                   expires_at=timezone.now() + timedelta(hours=1))
    assert client(token).get("/api/v1/devices/me/").status_code == 200
    DeviceToken.objects.unscoped().filter(device=d).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert client(token).get("/api/v1/devices/me/").status_code == 401
    with pytest.raises(ValidationFailure) as e:
        dev.register_device(actor=boss, terminal=till1, kind="display", name="x", expires_at=timezone.now() - timedelta(days=1))
    assert e.value.code == "bad_expiry"


def test_a_display_token_is_read_only_and_a_till_token_is_not(till_device, display_device):
    _, till_token = till_device
    _, display_token = display_device
    assert client(display_token).get("/api/v1/devices/me/").status_code == 200
    assert client(display_token).patch("/api/v1/devices/me/", {"app_version": "9"}, format="json").status_code == 403
    r = client(till_token).patch("/api/v1/devices/me/", {"app_version": "1.2.3"}, format="json")
    assert r.status_code == 200 and r.json()["app_version"] == "1.2.3"
    assert client(till_token).patch("/api/v1/devices/me/", {"kind": "display", "terminal": 999}, format="json").json()["kind"] == "terminal"


def test_device_tokens_do_not_open_the_normal_api_and_sessions_do_not_open_the_device_api(boss, till_device):
    _, token = till_device
    for url in ("/api/v1/sales/sales/", "/api/v1/sales/devices/", "/api/v1/accounting/accounts/?company=1"):
        assert client(token).get(url).status_code in (401, 403)
    c = APIClient()
    c.force_authenticate(boss)
    assert c.get("/api/v1/devices/me/").status_code in (401, 403)


def test_one_active_till_device_per_terminal(boss, till1, till2):  # noqa: F811
    d, _ = dev.register_device(actor=boss, terminal=till1, kind="terminal", name="A")
    with pytest.raises(Conflict) as e:
        dev.register_device(actor=boss, terminal=till1, kind="terminal", name="B")
    assert e.value.code == "terminal_already_registered"
    dev.register_device(actor=boss, terminal=till2, kind="terminal", name="other till")  # a different till is fine
    dev.register_device(actor=boss, terminal=till1, kind="display", name="d1")
    dev.register_device(actor=boss, terminal=till1, kind="display", name="d2")  # displays are unlimited
    dev.revoke_device(actor=boss, device=d, reason="replaced")
    dev.register_device(actor=boss, terminal=till1, kind="terminal", name="B")  # free again after revoking


def test_a_switched_off_terminal_locks_its_devices_out(boss, till_device, till1):
    from apps.sales.models import Terminal
    _, token = till_device
    Terminal.objects.unscoped().filter(pk=till1.pk).update(is_active=False)
    assert client(token).get("/api/v1/devices/me/").status_code == 401


def test_bad_registration_input(boss, till1):
    with pytest.raises(ValidationFailure) as e:
        dev.register_device(actor=boss, terminal=till1, kind="toaster", name="x")
    assert e.value.code == "bad_kind"
    with pytest.raises(ValidationFailure) as e:
        dev.register_device(actor=boss, terminal=till1, kind="display", name=" ")
    assert e.value.code == "name_required"


def test_permissions_and_branch_scope(boss, make_user, grant, company, till1, branch_b, loc_b1):  # noqa: F811
    nobody = make_user("nobody@x.com")
    with pytest.raises(PermissionFailure):
        dev.register_device(actor=nobody, terminal=till1, kind="display", name="x")
    mgr = Role.objects.create(name="DeviceMgr", permissions=["sales.device.manage", "sales.device.view"])
    b_user = grant(make_user("bmgr@x.com"), mgr, company, branch_b).user
    with pytest.raises(PermissionFailure):  # a branch-B manager cannot register a device on a branch-A till
        dev.register_device(actor=b_user, terminal=till1, kind="display", name="x")
    d, _ = dev.register_device(actor=boss, terminal=till1, kind="display", name="A screen")
    with pytest.raises(PermissionFailure):
        dev.revoke_device(actor=b_user, device=d, reason="no")
    c = APIClient()
    c.force_authenticate(b_user)
    assert c.get("/api/v1/sales/devices/").json()["results"] == []
    assert c.get(f"/api/v1/sales/devices/{d.pk}/").status_code == 404


def test_management_api_never_returns_secrets(boss, till1):
    c = APIClient()
    c.force_authenticate(boss)
    r = c.post("/api/v1/sales/devices/", {"terminal": till1.pk, "kind": "display", "name": "Screen", "serial": "S9"}, format="json")
    assert r.status_code == 201, r.content
    token, pk = r.json()["token"], r.json()["id"]
    assert token.startswith("aso_dev_")
    listing = c.get("/api/v1/sales/devices/").json()["results"][0]
    assert "token" not in listing and token not in str(c.get(f"/api/v1/sales/devices/{pk}/").json())
    assert listing["token_prefix"] and listing["status"] == "active"
    rot = c.post(f"/api/v1/sales/devices/{pk}/rotate-token/").json()["token"]
    assert rot != token and client(rot).get("/api/v1/devices/me/").status_code == 200
    assert c.post(f"/api/v1/sales/devices/{pk}/revoke/", {}, format="json").status_code == 400
    assert c.post(f"/api/v1/sales/devices/{pk}/revoke/", {"reason": "retired"}, format="json").json()["status"] == "revoked"
    assert client(rot).get("/api/v1/devices/me/").status_code == 401
