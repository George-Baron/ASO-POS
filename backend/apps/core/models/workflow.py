"""Document workflow state (doc 16, build step 1).

``WorkflowDocument`` is the abstract base every status-bearing document inherits. ``status`` can only be changed
through ``services.workflow.transition``; saving a changed status any other way raises ``WorkflowBypass``.
``StatusHistory`` is the append-only record of every change (database trigger in migration 0005).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.exceptions import DomainError

from .scoping import ScopedManager, ScopedModel, ScopedQuerySet

DRAFT, SUBMITTED, PENDING_APPROVAL, APPROVED, REJECTED = "draft", "submitted", "pending_approval", "approved", "rejected"
PROCESSING, PARTIALLY_COMPLETED, COMPLETED, CANCELLED = "processing", "partially_completed", "completed", "cancelled"
STATUS_CHOICES = [
    (DRAFT, "Draft"), (SUBMITTED, "Submitted"), (PENDING_APPROVAL, "Pending approval"), (APPROVED, "Approved"),
    (REJECTED, "Rejected"), (PROCESSING, "Processing"), (PARTIALLY_COMPLETED, "Partially completed"),
    (COMPLETED, "Completed"), (CANCELLED, "Cancelled"),
]
ALL_STATUSES = frozenset(s for s, _ in STATUS_CHOICES)


class WorkflowBypass(DomainError):
    status_code = 409
    code = "workflow_bypass"


class DocumentLocked(DomainError):
    status_code = 409
    code = "document_locked"


class WorkflowQuerySet(ScopedQuerySet):
    def update(self, **kwargs):
        if "status" in kwargs:
            raise WorkflowBypass("Status can only be changed through the workflow service.")
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        if "status" in fields:
            raise WorkflowBypass("Status can only be changed through the workflow service.")
        return super().bulk_update(objs, fields, *args, **kwargs)


class WorkflowManager(ScopedManager.from_queryset(WorkflowQuerySet)):  # type: ignore[misc]
    pass


class WorkflowDocument(ScopedModel):
    """Abstract base for documents that move through the workflow. Subclasses are scoped by company and branch."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    WORKFLOW_TYPE: str = ""  # the registered document type name

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=DRAFT, db_index=True)
    version = models.PositiveIntegerField(default=1)  # raised each time an approved document is reopened by an approved request

    # Once approved, the document's own fields are locked. Fields a later stage legitimately writes are listed per model.
    LOCKED_STATUSES = frozenset({APPROVED, PROCESSING, PARTIALLY_COMPLETED, COMPLETED})
    LOCK_EXEMPT_FIELDS: frozenset = frozenset({"updated_at", "version"})

    objects = WorkflowManager()

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values):
        inst = super().from_db(db, field_names, values)
        inst._loaded_status = inst.__dict__.get("status")
        return inst

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._loaded_status = self.__dict__.get("status")

    def save(self, *args, **kwargs):
        loaded = getattr(self, "_loaded_status", None)
        if not getattr(self, "_workflow_ok", False):
            if self._state.adding and self.status != DRAFT:
                raise WorkflowBypass(f"A new {self.WORKFLOW_TYPE or 'document'} must start as draft.")
            if not self._state.adding and loaded is not None and self.status != loaded:
                raise WorkflowBypass("Status can only be changed through the workflow service.")
            elif (not self._state.adding and loaded in self.LOCKED_STATUSES
                  and not set(kwargs.get("update_fields") or ["*"]) <= self.LOCK_EXEMPT_FIELDS):
                raise DocumentLocked(f"This {self.WORKFLOW_TYPE or 'document'} is {loaded} and locked. Ask for it to be reopened; "
                                     "that needs approval.")
        if getattr(self, "_workflow_ok", False):
            from django.db import connection, transaction
            with transaction.atomic():  # the database guard accepts a status change only inside this transaction
                with connection.cursor() as c:
                    c.execute("select set_config('aso.workflow_ok', '1', true)")
                super().save(*args, **kwargs)
        else:
            super().save(*args, **kwargs)
        self._loaded_status = self.status


class StatusHistory(ScopedModel):
    """One row per status change. Append-only: UPDATE and DELETE are rejected by a trigger."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company_id = models.BigIntegerField(db_index=True)
    branch_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    doc_type = models.CharField(max_length=60)
    doc_id = models.CharField(max_length=64)
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reason = models.CharField(max_length=500, blank=True)
    approval_request_id = models.BigIntegerField(null=True, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["doc_type", "doc_id"])]
