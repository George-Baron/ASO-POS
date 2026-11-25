from django.db import models

from .scoping import ScopedModel


class AuditEvent(ScopedModel):
    """Append-only audit trail. UPDATE and DELETE are rejected by a database trigger
    (see migration 0002_audit_immutable). Actor, company and branch are stored as plain ids
    plus an email snapshot so history survives later changes to those rows."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    actor_email = models.CharField(max_length=254, blank=True)
    company_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    branch_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    action = models.CharField(max_length=80, db_index=True)
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    extra = models.JSONField(null=True, blank=True)
    request_id = models.CharField(max_length=64, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    terminal_id = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["object_type", "object_id"])]
