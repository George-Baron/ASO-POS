"""Signed webhooks. One delivery row per (endpoint, event id); retries back off and stop; receivers dedupe by event id."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import urllib.error
import urllib.request
from datetime import timedelta
from urllib.parse import urlparse

from django.utils import timezone

from apps.core.exceptions import NotFound, ValidationFailure
from apps.core.services import audit, rbac
from apps.integration.models import IntegrationLog, WebhookDelivery, WebhookEndpoint
from apps.integration.services.keys import log

BACKOFF_SECONDS = [60, 300, 1800, 7200, 43200]  # 1m, 5m, 30m, 2h, 12h; after the last retry the delivery is marked failed
SIGNATURE_HEADER = "X-Aso-Signature"


def _blocked_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast or a.is_unspecified


def check_url(url: str, *, resolve: bool = False) -> None:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or not host:
        raise ValidationFailure("Webhook addresses must start with https://.", code="https_required")
    if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        raise ValidationFailure("That address points inside your own network.", code="private_address")
    try:
        if _blocked_ip(host):
            raise ValidationFailure("That address points inside your own network.", code="private_address")
    except ValueError:
        if resolve:
            for info in socket.getaddrinfo(host, p.port or 443):
                if _blocked_ip(info[4][0]):
                    raise ValidationFailure("That address points inside your own network.", code="private_address") from None


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def verify(secret: str, header: str, body: bytes) -> bool:
    """What a receiver runs: header looks like 't=<unix>,v1=<hex>'."""
    try:
        parts = dict(x.split("=", 1) for x in header.split(","))
        return hmac.compare_digest(parts["v1"], sign(secret, parts["t"], body))
    except (KeyError, ValueError):
        return False


def create_endpoint(*, actor, company, url: str, event_types: list[str]) -> tuple[WebhookEndpoint, str]:
    rbac.require_company_perm(actor, "integration.webhook.manage", company.pk)
    check_url(url)
    secret = "whsec_" + secrets.token_urlsafe(32)
    ep = WebhookEndpoint.objects.unscoped().create(company=company, url=url, secret=secret, event_types=sorted(set(event_types)), created_by=actor)
    audit.record(action="integration.webhook.create", actor=actor, obj=ep, extra={"url": url})
    return ep, secret


def set_active(*, actor, endpoint_id: int, active: bool) -> WebhookEndpoint:
    ep = WebhookEndpoint.objects.unscoped().filter(pk=endpoint_id).first()
    if ep is None:
        raise NotFound("Unknown webhook.")
    rbac.require_company_perm(actor, "integration.webhook.manage", ep.company_id)
    ep.active = active
    ep.save(update_fields=["active", "updated_at"])
    audit.record(action="integration.webhook.active", actor=actor, obj=ep, extra={"active": active})
    return ep


def publish(*, company_id: int, event_type: str, payload: dict, event_id: str) -> int:
    """Queue the event for every matching endpoint. Publishing the same event id again changes nothing."""
    made = 0
    for ep in WebhookEndpoint.objects.unscoped().filter(company_id=company_id, active=True):
        if ep.event_types and event_type not in ep.event_types:
            continue
        _, created = WebhookDelivery.objects.unscoped().get_or_create(endpoint=ep, event_id=event_id, defaults={
            "event_type": event_type, "payload": payload, "next_attempt_at": timezone.now()})
        made += created
    return made


def retry_now(*, actor, delivery_id: int) -> WebhookDelivery:
    d = WebhookDelivery.objects.unscoped().select_related("endpoint").filter(pk=delivery_id).first()
    if d is None:
        raise NotFound("Unknown delivery.")
    rbac.require_company_perm(actor, "integration.webhook.manage", d.endpoint.company_id)
    if d.status == d.DELIVERED:
        raise ValidationFailure("Already delivered.", code="already_delivered")
    d.status, d.next_attempt_at = d.PENDING, timezone.now()
    d.save(update_fields=["status", "next_attempt_at", "updated_at"])
    return d


def http_transport(url: str, headers: dict, body: bytes) -> int:
    check_url(url, resolve=True)
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310 - https and public address enforced above
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def deliver_due(*, transport=http_transport, now=None, limit: int = 100) -> dict:
    now = now or timezone.now()
    out = {"delivered": 0, "retry": 0, "failed": 0}
    ids = list(WebhookDelivery.objects.unscoped().filter(status="pending", next_attempt_at__lte=now, endpoint__active=True).order_by("next_attempt_at").values_list("pk", flat=True)[:limit])
    for pk in ids:
        d = WebhookDelivery.objects.unscoped().select_related("endpoint").get(pk=pk)
        body = json.dumps({"id": d.event_id, "type": d.event_type, "data": d.payload}, sort_keys=True).encode()
        ts = str(int(now.timestamp()))
        headers = {"Content-Type": "application/json", "X-Aso-Event-Id": d.event_id, "X-Aso-Event-Type": d.event_type,
                   SIGNATURE_HEADER: f"t={ts},v1={sign(d.endpoint.secret, ts, body)}"}
        try:
            code, err = transport(d.endpoint.url, headers, body), ""
        except Exception as e:  # noqa: BLE001 - a failing receiver must never stop the batch
            code, err = 0, f"{type(e).__name__}: {e}"[:300]
        d.attempts += 1
        if 200 <= code < 300:
            d.status, d.delivered_at, d.last_error = d.DELIVERED, now, ""
            out["delivered"] += 1
        else:
            d.last_error = err or f"Receiver answered {code}"
            if d.attempts > len(BACKOFF_SECONDS):
                d.status = d.FAILED
                out["failed"] += 1
            else:
                d.next_attempt_at = now + timedelta(seconds=BACKOFF_SECONDS[d.attempts - 1])
                out["retry"] += 1
        d.save()
        log(company_id=d.endpoint.company_id, direction=IntegrationLog.OUT, subject=f"endpoint {d.endpoint_id}", action=d.event_type, status_code=code, detail=d.last_error)
    return out
