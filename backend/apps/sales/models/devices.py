"""Device registry (doc 16 step 9): the tills and customer displays a company has registered, each with one
revocable token. Tokens are random, shown once, and stored only as a hash."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel
from apps.core.models.tenancy import TimeStamped

TERMINAL, DISPLAY = "terminal", "display"
KINDS = [(TERMINAL, "Till (can record sales)"), (DISPLAY, "Customer display (read only)")]


class Device(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey("sales.Terminal", on_delete=models.PROTECT, related_name="devices")
    kind = models.CharField(max_length=10, choices=KINDS)
    name = models.CharField(max_length=100)
    serial = models.CharField(max_length=100, blank=True)  # hardware identifier, informational
    app_version = models.CharField(max_length=40, blank=True)  # reported by the device itself
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    last_seen_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    revoke_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            # a till can be driven by one registered device at a time; displays are unlimited
            models.UniqueConstraint(fields=["terminal"], condition=models.Q(kind="terminal", revoked_at__isnull=True),
                                    name="uniq_active_terminal_device"),
            models.CheckConstraint(condition=models.Q(kind__in=["terminal", "display"]), name="device_kind_valid"),
        ]
        indexes = [models.Index(fields=["company", "branch", "kind"])]

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None


class DeviceToken(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "device__company_id"
    SCOPE_BRANCH = "device__branch_id"

    device = models.ForeignKey(Device, on_delete=models.PROTECT, related_name="tokens")
    token_hash = models.CharField(max_length=64, unique=True)  # sha256 of the token; the token itself is never stored
    prefix = models.CharField(max_length=16)  # first characters, so an admin can tell tokens apart
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device"], condition=models.Q(revoked_at__isnull=True),
                                               name="uniq_active_token_per_device")]
