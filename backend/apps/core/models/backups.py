from django.db import models

from .identity import User
from .scoping import TimeStamped


class BackupRun(TimeStamped):
    """One database backup file. ``tested_at`` stays empty until a test restore into a scratch database succeeds;
    an untested backup is shown as such."""

    OK, FAILED = "ok", "failed"
    file_name = models.CharField(max_length=300, blank=True)
    size_bytes = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=8, default=OK)
    error = models.CharField(max_length=500, blank=True)
    started_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    scheduled = models.BooleanField(default=False)
    tested_at = models.DateTimeField(null=True, blank=True)
    test_result = models.CharField(max_length=300, blank=True)
    test_ok = models.BooleanField(null=True)

    class Meta:
        ordering = ["-id"]


class RestoreRequest(TimeStamped):
    """Restoring needs a reason and two different people: one asks, another approves."""

    PENDING, APPROVED, REJECTED, DONE = "pending", "approved", "rejected", "done"
    backup = models.ForeignKey(BackupRun, on_delete=models.PROTECT, related_name="restore_requests")
    reason = models.CharField(max_length=500)
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decision_note = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, default=PENDING)
    decided_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
