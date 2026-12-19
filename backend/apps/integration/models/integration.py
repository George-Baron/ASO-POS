"""API keys, signed webhooks and the integration log."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped

U = settings.AUTH_USER_MODEL


class _Co(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True


class ApiKey(_Co):
    """The secret is shown once and only its hash is kept. A key can never do more than its scopes AND its creator's current permissions."""
    name = models.CharField(max_length=100)
    prefix = models.CharField(max_length=12, unique=True)
    secret_hash = models.CharField(max_length=64)
    scopes = models.JSONField(default=list)
    rate_per_minute = models.PositiveIntegerField(default=60)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    last_used_at = models.DateTimeField(null=True, blank=True)


class WebhookEndpoint(_Co):
    url = models.URLField(max_length=500)
    secret = models.CharField(max_length=80)  # needed to sign; shown once to the creator
    event_types = models.JSONField(default=list)  # empty = every event
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")


class WebhookDelivery(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "endpoint__company_id"
    SCOPE_VISIBILITY = "any"
    PENDING, DELIVERED, FAILED = "pending", "delivered", "failed"
    endpoint = models.ForeignKey(WebhookEndpoint, on_delete=models.PROTECT, related_name="deliveries")
    event_id = models.CharField(max_length=64)
    event_type = models.CharField(max_length=80)
    payload = models.JSONField()
    status = models.CharField(max_length=12, default=PENDING)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    last_error = models.CharField(max_length=300, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["endpoint", "event_id"], name="uniq_delivery_event")]  # one delivery row per event per endpoint


class IntegrationLog(_Co):
    IN, OUT = "in", "out"
    direction = models.CharField(max_length=3)
    request_id = models.CharField(max_length=64, blank=True)
    subject = models.CharField(max_length=100)  # key prefix or endpoint id
    action = models.CharField(max_length=200)  # path or event type
    status_code = models.PositiveIntegerField(default=0)
    detail = models.CharField(max_length=300, blank=True)
