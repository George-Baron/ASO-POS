"""Criterion 9 (OpenAPI), health endpoints, outbox, bootstrap command, import contracts."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.core import events
from apps.core.models import OutboxEvent, Role, RoleAssignment, User

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[3]


def test_openapi_schema_and_swagger_served(api):
    r = api.get("/api/schema/?format=json")
    assert r.status_code == 200
    schema = json.loads(r.content)
    paths = schema["paths"]
    for p in ("/api/v1/auth/login/", "/api/v1/approvals/", "/api/v1/approvals/{id}/approve/",
              "/api/v1/audit-events/", "/api/v1/warehouses/", "/api/v1/role-assignments/"):
        assert p in paths, p
    docs = api.get("/api/docs/")
    assert docs.status_code == 200 and b"swagger" in docs.content.lower()


def test_openapi_schema_generates_without_warnings_or_errors():
    proc = subprocess.run(
        [sys.executable, "manage.py", "spectacular", "--validate", "--fail-on-warn", "--file", "/dev/null"],
        cwd=BACKEND, capture_output=True, text=True,
        env={**__import__("os").environ, "DJANGO_SETTINGS_MODULE": "config.settings_test"},
    )
    assert proc.returncode == 0, proc.stderr[-3000:]


def test_health_and_readiness(api):
    assert api.get("/health/").json() == {"status": "ok"}
    assert api.get("/ready/").json() == {"status": "ready"}


def test_every_api_viewset_fails_closed_without_a_permission_map_entry(api_as, make_user, company):
    """ActionPermission denies any action not explicitly mapped."""
    from apps.core.api.permissions import ActionPermission

    class V:
        action = "unmapped"
        permission_map = {"list": "core.company.view"}

    assert ActionPermission().has_permission(type("R", (), {"user": make_user()})(), V()) is False


def test_outbox_written_in_same_transaction_and_dispatched_once():
    seen = []
    events.subscribe("core.test_event", seen.append, atomic=False)
    try:
        events.emit("core.test_event", {"n": 1})
        assert OutboxEvent.objects.filter(dispatched_at__isnull=True).count() == 1
        assert seen == []  # async handlers do not run inline
        assert events.dispatch_pending() == 1
        assert seen == [{"n": 1}]
        assert events.dispatch_pending() == 0  # not delivered twice
    finally:
        events._async_handlers["core.test_event"].remove(seen.append)


def test_outbox_failure_is_retried_not_lost():
    calls = {"n": 0}

    def flaky(_):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary")

    events.subscribe("core.flaky", flaky, atomic=False)
    try:
        events.emit("core.flaky", {})
        assert events.dispatch_pending() == 0
        row = OutboxEvent.objects.get(name="core.flaky")
        assert row.dispatched_at is None and row.attempts == 1
        assert events.dispatch_pending() == 1
    finally:
        events._async_handlers["core.flaky"].remove(flaky)


def test_bootstrap_command_creates_admin_owner_and_default_roles(monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("a-long-bootstrap-passphrase-1\n"))
    call_command("bootstrap_org", organisation="Aso", company_code="ASO", company_name="Aso Ltd",
                 admin_email="Root@Example.com", password_stdin=True)
    u = User.objects.get(email="root@example.com")
    assert u.is_superuser and u.check_password("a-long-bootstrap-passphrase-1")
    assert RoleAssignment.objects.unscoped().filter(user=u, role__name="Owner", branch__isnull=True).exists()
    assert set(Role.objects.values_list("name", flat=True)) >= {"Owner", "Branch Manager", "Approver", "Clerk", "Auditor"}
    owner = Role.objects.get(name="Owner")
    assert owner.requires_mfa and owner.permissions == ["*"]
    monkeypatch.setattr("sys.stdin", io.StringIO("a-long-bootstrap-passphrase-1\n"))  # stdin was consumed
    call_command("bootstrap_org", organisation="Aso", company_code="ASO", company_name="Aso Ltd",
                 admin_email="Root@Example.com", password_stdin=True)  # idempotent
    assert User.objects.count() == 1


def test_default_roles_only_use_catalogued_permissions():
    from apps.core.permissions_catalogue import is_valid_permission
    from apps.core.services.bootstrap import DEFAULT_ROLES

    for name, spec in DEFAULT_ROLES.items():
        for p in spec["permissions"]:
            assert is_valid_permission(p), (name, p)


def test_import_contracts_hold():
    proc = subprocess.run([sys.executable, "-m", "importlinter.cli"] if False else ["lint-imports"],
                          cwd=BACKEND, capture_output=True, text=True,
                          env={**__import__("os").environ, "PATH": str(Path(sys.executable).parent) + ":" +
                               __import__("os").environ["PATH"]})
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-1000:]


# --- client IP / throttle spoofing -----------------------------------------------------------------------
@pytest.mark.parametrize("proxies,xff,remote,expected", [
    (0, "6.6.6.6", "10.0.0.5", "10.0.0.5"),                 # no proxy configured: header is ignored entirely
    (1, "", "10.0.0.5", "10.0.0.5"),                        # no header: socket address
    (1, "203.0.113.7", "10.0.0.5", "203.0.113.7"),          # normal request through our proxy
    (1, "6.6.6.6, 203.0.113.7", "10.0.0.5", "203.0.113.7"), # client forged a leading hop: ignored
    (2, "6.6.6.6, 203.0.113.7, 172.16.0.2", "10.0.0.5", "203.0.113.7"),
    (2, "203.0.113.7", "10.0.0.5", "10.0.0.5"),             # fewer hops than trusted proxies: do not trust it
])
def test_client_ip_trusts_only_our_proxies(settings, proxies, xff, remote, expected):
    from django.test import RequestFactory

    from apps.core.middleware import _client_ip

    settings.TRUSTED_PROXY_COUNT = proxies
    req = RequestFactory().get("/", HTTP_X_FORWARDED_FOR=xff, REMOTE_ADDR=remote)
    assert _client_ip(req) == expected


def test_audit_ip_cannot_be_spoofed_through_the_api(api_as, admin_user, company, settings):
    from apps.core.models import AuditEvent

    settings.TRUSTED_PROXY_COUNT = 1
    api_as(admin_user).post("/api/v1/branches/", {"company": company.pk, "code": "S1", "name": "S"}, format="json",
                            HTTP_X_FORWARDED_FOR="6.6.6.6, 198.51.100.9")
    assert AuditEvent.objects.unscoped().get(action="branch.create").ip == "198.51.100.9"


def test_throttle_uses_the_same_trusted_proxy_count():
    from django.conf import settings

    assert settings.REST_FRAMEWORK["NUM_PROXIES"] == settings.TRUSTED_PROXY_COUNT
