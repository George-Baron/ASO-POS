"""Database backups with a real test restore, and a two-person restore gate.

* ``run_backup`` writes a pg_dump custom-format file under BACKUP_DIR and records size and SHA-256.
* ``verify_restore`` restores that file into a scratch database, counts the tables, drops the scratch database, and logs the result.
  A backup that was never test-restored shows as untested.
* ``request_restore`` needs a reason; ``decide_restore`` needs a different person. Nothing here overwrites the live
  database: the actual restore is the ``restore_backup`` management command, which refuses an unapproved request and
  refuses the live database name unless told otherwise.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import BackupRun, RestoreRequest
from apps.core.services import audit, rbac


def backup_dir() -> Path:
    d = Path(getattr(settings, "BACKUP_DIR", "") or (Path(settings.BASE_DIR) / "backups"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _db() -> dict:
    return settings.DATABASES["default"]


def _env() -> dict:
    env = dict(os.environ)
    if _db().get("PASSWORD"):
        env["PGPASSWORD"] = str(_db()["PASSWORD"])
    return env


def _conn_args(dbname: str | None = None) -> list[str]:
    d = _db()
    args = ["-h", str(d.get("HOST") or "localhost"), "-p", str(d.get("PORT") or 5432), "-U", str(d.get("USER") or "")]
    if dbname is not None:
        args += ["-d", dbname]
    return args


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise ValidationFailure(f"{name} is not installed on this computer. Install the PostgreSQL client tools and try again.", code="tool_missing")
    return path


def run_backup(*, actor, scheduled: bool = False) -> BackupRun:
    if actor is not None:
        rbac.require_perm(actor, "core.backup.manage")
    name = f"aso-{timezone.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.dump"
    path = backup_dir() / name
    run = BackupRun.objects.create(file_name=name, started_by=actor, scheduled=scheduled, status=BackupRun.OK)
    try:
        subprocess.run([_tool("pg_dump"), "-Fc", "--no-owner", "-f", str(path), *_conn_args(_db()["NAME"])], check=True, capture_output=True, env=_env(), timeout=1800)
        data = path.read_bytes()
        run.size_bytes, run.sha256 = len(data), hashlib.sha256(data).hexdigest()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValidationFailure, OSError) as e:
        run.status = BackupRun.FAILED
        run.error = (getattr(e, "stderr", b"") or str(e).encode())[:480].decode("utf-8", "replace") if not isinstance(e, ValidationFailure) else e.message[:480]
    run.save()
    audit.record(action="backup.run" if run.status == BackupRun.OK else "backup.failed", actor=actor, object_type="core.backuprun", object_id=str(run.pk), extra={"scheduled": scheduled})
    return run


def _scratch_name() -> str:
    return f"aso_restore_test_{uuid.uuid4().hex[:8]}"


def verify_restore(*, actor, backup: BackupRun) -> BackupRun:
    rbac.require_perm(actor, "core.backup.manage")
    path = backup_dir() / backup.file_name
    if backup.status != BackupRun.OK or not path.exists():
        raise Conflict("This backup file is not available.", code="backup_missing")
    if hashlib.sha256(path.read_bytes()).hexdigest() != backup.sha256:
        backup.tested_at, backup.test_ok, backup.test_result = timezone.now(), False, "The file does not match its recorded checksum."
        backup.save(update_fields=["tested_at", "test_ok", "test_result", "updated_at"])
        audit.record(action="backup.test_failed", actor=actor, object_type="core.backuprun", object_id=str(backup.pk))
        return backup
    scratch = _scratch_name()
    ok, result = False, ""
    try:
        subprocess.run([_tool("createdb"), *_conn_args()[:6], scratch], check=True, capture_output=True, env=_env(), timeout=120)
        r = subprocess.run([_tool("pg_restore"), "--no-owner", "--exit-on-error", *_conn_args(scratch), str(path)], capture_output=True, env=_env(), timeout=1800)
        if r.returncode != 0:
            result = "Restore into a scratch database failed: " + r.stderr.decode("utf-8", "replace")[:200]
        else:
            q = subprocess.run([_tool("psql"), *_conn_args(scratch), "-At", "-c", "select count(*) from information_schema.tables where table_schema='public'"], check=True, capture_output=True, env=_env(), timeout=120)
            n = int(q.stdout.decode().strip() or 0)
            live = _live_table_count()
            ok = n > 0 and n == live
            result = f"Restored into a scratch database: {n} tables (live has {live})." if ok else f"Table count differs: restored {n}, live {live}."
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValidationFailure) as e:
        result = "Test restore could not run: " + (e.message if isinstance(e, ValidationFailure) else (getattr(e, "stderr", b"") or b"").decode("utf-8", "replace")[:200] or str(e))
    finally:
        subprocess.run([shutil.which("dropdb") or "dropdb", "--if-exists", *_conn_args()[:6], scratch], capture_output=True, env=_env())
    backup.tested_at, backup.test_ok, backup.test_result = timezone.now(), ok, result[:300]
    backup.save(update_fields=["tested_at", "test_ok", "test_result", "updated_at"])
    audit.record(action="backup.test_ok" if ok else "backup.test_failed", actor=actor, object_type="core.backuprun", object_id=str(backup.pk), extra={"result": result[:200]})
    return backup


def _live_table_count() -> int:
    with connection.cursor() as c:
        c.execute("select count(*) from information_schema.tables where table_schema='public'")
        return int(c.fetchone()[0])


@transaction.atomic
def request_restore(*, actor, backup: BackupRun, reason: str) -> RestoreRequest:
    rbac.require_perm(actor, "core.backup.manage")
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required.", code="reason_required")
    if backup.status != BackupRun.OK:
        raise Conflict("This backup is not usable.", code="backup_missing")
    req = RestoreRequest.objects.create(backup=backup, reason=reason.strip()[:500], requested_by=actor)
    audit.record(action="restore.request", actor=actor, object_type="core.restorerequest", object_id=str(req.pk), extra={"backup": backup.pk})
    return req


@transaction.atomic
def decide_restore(*, actor, request: RestoreRequest, approve: bool, note: str = "") -> RestoreRequest:
    rbac.require_perm(actor, "core.backup.approve")
    if request.status != RestoreRequest.PENDING:
        raise Conflict(f"This request is already {request.status}.", code="not_pending")
    if request.requested_by_id == actor.pk:
        raise PermissionFailure("The person who asked for a restore cannot approve it.", code="sod_creator")
    request.status = RestoreRequest.APPROVED if approve else RestoreRequest.REJECTED
    request.decided_by, request.decided_at, request.decision_note = actor, timezone.now(), (note or "")[:300]
    request.save()
    audit.record(action="restore.approve" if approve else "restore.reject", actor=actor, object_type="core.restorerequest", object_id=str(request.pk))
    return request


def restore_into(*, request: RestoreRequest, target_db: str, allow_live: bool = False) -> None:
    """Run by the ``restore_backup`` command after approval. Refuses anything unapproved and the live database by default."""
    if request.status != RestoreRequest.APPROVED:
        raise PermissionFailure("This restore has not been approved by a second person.", code="not_approved")
    if target_db == _db()["NAME"] and not allow_live:
        raise ValidationFailure("This is the live database. Restore into a copy first, or pass --allow-live.", code="live_database")
    path = backup_dir() / request.backup.file_name
    if hashlib.sha256(path.read_bytes()).hexdigest() != request.backup.sha256:
        raise Conflict("The backup file does not match its checksum.", code="checksum_mismatch")
    subprocess.run([_tool("createdb"), *_conn_args()[:6], target_db], capture_output=True, env=_env())  # exists already is fine
    subprocess.run([_tool("pg_restore"), "--no-owner", "--clean", "--if-exists", *_conn_args(target_db), str(path)], check=True, capture_output=True, env=_env(), timeout=3600)
    request.status, request.done_at = RestoreRequest.DONE, timezone.now()
    request.save(update_fields=["status", "done_at", "updated_at"])
    audit.record(action="restore.done", actor=request.decided_by, object_type="core.restorerequest", object_id=str(request.pk), extra={"target": target_db})
