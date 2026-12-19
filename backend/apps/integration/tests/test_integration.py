"""Step 10 integration: API keys (scoped, hashed, rate-limited, revoked at once) and signed webhooks that deliver once."""
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.core import events
from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.core.models import Role
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.integration.models import ApiKey, IntegrationLog, WebhookDelivery
from apps.integration.services import hooks, keys, webhooks

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("boss@x.com"), roles["admin"], company).user


def call(api, path, raw=None):
    return api.get(path, HTTP_AUTHORIZATION=f"Api-Key {raw}" if raw else "")


def test_a_key_is_shown_once_stored_hashed_and_cannot_exceed_its_creator(boss, company, make_user, grant):
    key, raw = keys.create_key(actor=boss, company=company, name="Shop sync", scopes=["catalog.product.view"])
    assert raw.startswith(key.prefix + ".") and raw.split(".", 1)[1] not in key.secret_hash and key.secret_hash != raw
    assert not any(raw.split(".", 1)[1] in str(v) for v in ApiKey.objects.unscoped().values())
    limited = Role.objects.create(name="Key manager", permissions=["integration.apikey.manage", "catalog.product.view"])
    mgr = grant(make_user("mgr@x.com"), limited, company).user
    with pytest.raises(PermissionFailure) as e:
        keys.create_key(actor=mgr, company=company, name="Too much", scopes=["payroll.run.view"])
    assert e.value.code == "scope_exceeds_creator"
    with pytest.raises(ValidationFailure):
        keys.create_key(actor=boss, company=company, name="x", scopes=["not.a.permission"])


def test_a_revoked_key_is_refused_at_once(boss, company, api_as):
    from rest_framework.test import APIClient
    key, raw = keys.create_key(actor=boss, company=company, name="k", scopes=["catalog.product.view"])
    anon = APIClient()
    assert call(anon, "/api/v1/ext/ping/", raw).status_code == 200
    assert call(anon, "/api/v1/ext/variants/", raw).status_code == 200
    keys.revoke_key(actor=boss, key_id=key.pk)
    r = call(anon, "/api/v1/ext/ping/", raw)
    assert r.status_code == 401
    assert call(anon, "/api/v1/ext/ping/", "ak_nope.wrong").status_code == 401 and call(anon, "/api/v1/ext/ping/").status_code in (401, 403)


def test_a_key_only_does_what_its_scope_and_its_creator_allow(boss, company):
    from rest_framework.test import APIClient
    _, raw = keys.create_key(actor=boss, company=company, name="ping only", scopes=["inventory.stock.view"])
    anon = APIClient()
    assert call(anon, "/api/v1/ext/ping/", raw).status_code == 200
    r = call(anon, "/api/v1/ext/variants/", raw)
    assert r.status_code == 403 and r.json()["code"] == "scope_denied"


def test_a_key_loses_power_when_its_creator_loses_the_permission(make_user, grant, company):
    from rest_framework.test import APIClient

    from apps.core.models import RoleAssignment
    from apps.core.services import rbac
    role = Role.objects.create(name="Key user", permissions=["integration.apikey.manage", "catalog.product.view"])
    u = grant(make_user("ku@x.com"), role, company).user
    _, raw = keys.create_key(actor=u, company=company, name="k", scopes=["catalog.product.view"])
    anon = APIClient()
    assert call(anon, "/api/v1/ext/variants/", raw).status_code == 200
    RoleAssignment.objects.unscoped().filter(user=u).delete()
    rbac.invalidate(u)
    assert call(anon, "/api/v1/ext/variants/", raw).status_code == 403


def test_the_rate_limit_answers_429_and_every_call_is_logged_with_a_request_id(boss, company):
    from rest_framework.test import APIClient
    key, raw = keys.create_key(actor=boss, company=company, name="slow", scopes=["catalog.product.view"], rate_per_minute=2)
    anon = APIClient()
    codes = [call(anon, "/api/v1/ext/ping/", raw, ).status_code for _ in range(4)]
    assert codes == [200, 200, 429, 429]
    logs = IntegrationLog.objects.unscoped().filter(direction="in", subject=key.prefix)
    assert sorted(set(logs.values_list("status_code", flat=True))) == [200, 429]
    r = anon.get("/api/v1/ext/ping/", HTTP_AUTHORIZATION=f"Api-Key {raw}")
    assert r.headers.get("X-Request-ID")


def test_management_screens_need_their_permissions(boss, company, make_user, grant, api_as):
    nobody = grant(make_user("n@x.com"), Role.objects.create(name="Nobody", permissions=["catalog.product.view"]), company).user
    assert api_as(nobody).get(f"/api/v1/integration/keys/?company={company.pk}").status_code == 403
    assert api_as(nobody).get(f"/api/v1/integration/log/?company={company.pk}").status_code == 403
    c = api_as(boss)
    r = c.post("/api/v1/integration/keys/", {"company": company.pk, "name": "A", "scopes": ["catalog.product.view"]}, format="json")
    assert r.status_code == 201 and "secret" in r.json()
    listed = c.get(f"/api/v1/integration/keys/?company={company.pk}").json()["results"]
    assert listed and "secret" not in listed[0] and "secret_hash" not in listed[0]


class Receiver:
    """A consumer that dedupes by event id, as the contract asks, and can be made to fail."""
    def __init__(self, secret):
        self.secret, self.seen, self.calls, self.fail = secret, {}, 0, 0

    def __call__(self, url, headers, body):
        self.calls += 1
        if self.fail:
            self.fail -= 1
            return 500
        assert webhooks.verify(self.secret, headers[webhooks.SIGNATURE_HEADER], body)
        self.seen.setdefault(headers["X-Aso-Event-Id"], body)
        return 200


def test_webhook_retry_delivers_once_to_a_consumer_that_dedupes_by_event_id(boss, company):
    ep, secret = webhooks.create_endpoint(actor=boss, company=company, url="https://hooks.example.com/aso", event_types=["approval.approved"])
    assert webhooks.publish(company_id=company.pk, event_type="approval.approved", payload={"x": 1}, event_id="evt-1") == 1
    assert webhooks.publish(company_id=company.pk, event_type="approval.approved", payload={"x": 1}, event_id="evt-1") == 0  # same event again: nothing new
    assert webhooks.publish(company_id=company.pk, event_type="stock.low", payload={}, event_id="evt-2") == 0  # not subscribed
    rx = Receiver(secret)
    rx.fail = 2
    now = timezone.now()
    assert webhooks.deliver_due(transport=rx, now=now) == {"delivered": 0, "retry": 1, "failed": 0}
    assert webhooks.deliver_due(transport=rx, now=now + timedelta(seconds=30))["retry"] == 0  # backoff holds it back
    assert webhooks.deliver_due(transport=rx, now=now + timedelta(seconds=61))["retry"] == 1
    assert webhooks.deliver_due(transport=rx, now=now + timedelta(seconds=61 + 301))["delivered"] == 1
    assert webhooks.deliver_due(transport=rx, now=now + timedelta(days=2)) == {"delivered": 0, "retry": 0, "failed": 0}
    d = WebhookDelivery.objects.unscoped().get()
    assert d.status == "delivered" and d.attempts == 3 and len(rx.seen) == 1 and rx.calls == 3
    assert IntegrationLog.objects.unscoped().filter(direction="out").count() == 3


def test_a_delivery_that_never_succeeds_stops_as_failed_and_can_be_retried(boss, company):
    ep, secret = webhooks.create_endpoint(actor=boss, company=company, url="https://hooks.example.com/aso", event_types=[])
    webhooks.publish(company_id=company.pk, event_type="x.y", payload={}, event_id="e")
    rx = Receiver(secret)
    rx.fail = 99
    t = timezone.now()
    for _ in range(len(webhooks.BACKOFF_SECONDS) + 1):
        t += timedelta(days=1)
        webhooks.deliver_due(transport=rx, now=t)
    d = WebhookDelivery.objects.unscoped().get()
    assert d.status == "failed" and d.attempts == len(webhooks.BACKOFF_SECONDS) + 1
    before = rx.calls
    webhooks.deliver_due(transport=rx, now=t + timedelta(days=5))
    assert rx.calls == before
    rx.fail = 0
    webhooks.retry_now(actor=boss, delivery_id=d.pk)
    assert webhooks.deliver_due(transport=rx, now=t + timedelta(days=6))["delivered"] == 1


def test_webhook_addresses_must_be_public_https_and_signatures_cannot_be_forged(boss, company):
    for url in ["http://hooks.example.com/x", "https://localhost/x", "https://127.0.0.1/x", "https://10.0.0.5/x", "https://169.254.169.254/latest", "https://db.internal/x"]:
        with pytest.raises(ValidationFailure):
            webhooks.create_endpoint(actor=boss, company=company, url=url, event_types=[])
    body = b'{"a":1}'
    sig = f"t=1,v1={webhooks.sign('s1', '1', body)}"
    assert webhooks.verify("s1", sig, body) and not webhooks.verify("s2", sig, body) and not webhooks.verify("s1", sig, b'{"a":2}') and not webhooks.verify("s1", "junk", body)


def test_an_approved_request_reaches_the_webhook_queue_only_through_the_outbox(boss, company):
    webhooks.create_endpoint(actor=boss, company=company, url="https://hooks.example.com/aso", event_types=["approval.approved"])
    hooks.register()  # idempotent enough for a test: handlers list dedupes by event id below
    events.emit(events.APPROVAL_APPROVED, {"request_id": 77, "company_id": company.pk, "reference": "R-77"})
    assert WebhookDelivery.objects.unscoped().count() == 0
    events.dispatch_pending()
    assert WebhookDelivery.objects.unscoped().filter(event_id="approval.approved:77").count() == 1
