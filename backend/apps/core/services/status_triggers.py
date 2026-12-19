"""Database triggers that make "no status changes without a history row" true even for raw SQL.

* Workflow documents (``WorkflowDocument`` subclasses): a status change is refused unless the workflow service set
  ``aso.workflow_ok`` inside the same transaction. The service writes the rich history row itself.
* Every other table that has a ``status`` and a ``company_id``: any status change writes a ``StatusHistory`` row, with the
  actor and reason when the code supplied them (see ``status_change``) and without them when it did not.

Installed after every migrate (idempotent), so a new document table is covered the first time migrate runs.
"""

from __future__ import annotations

from contextlib import contextmanager

from django.apps import apps
from django.db import connection, transaction

SKIP_LABELS = {"core.statushistory"}


def _tables():
    """(model, is_workflow) for every concrete model with a status column that this module covers."""
    from apps.core.models.workflow import WorkflowDocument

    out = []
    for m in apps.get_models():
        if m._meta.proxy or m._meta.abstract or m._meta.label_lower in SKIP_LABELS:
            continue
        names = {f.name for f in m._meta.concrete_fields}
        if "status" not in names or "company" not in names and "company_id" not in names:
            continue
        out.append((m, issubclass(m, WorkflowDocument)))
    return out


def install(**_kwargs) -> None:
    with connection.cursor() as c, transaction.atomic():
        for m, is_wf in _tables():
            t = m._meta.db_table
            cols = {f.column for f in m._meta.concrete_fields}
            fn, trg = f"aso_status_guard_{t}"[:60], f"aso_status_trg_{t}"[:60]
            if is_wf:
                body = """
                IF TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status
                   AND coalesce(current_setting('aso.workflow_ok', true), '') <> '1' THEN
                    RAISE EXCEPTION 'Status of % can only change through the workflow service.', TG_TABLE_NAME USING ERRCODE = 'P0001';
                END IF;
                RETURN NEW;"""
            else:
                branch = "NEW.branch_id" if "branch_id" in cols else "NULL"
                label = m._meta.label_lower.replace("'", "")
                body = f"""
                IF TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status THEN
                    INSERT INTO core_statushistory (company_id, branch_id, doc_type, doc_id, from_status, to_status, actor_id, reason, approval_request_id, occurred_at)
                    VALUES (NEW.company_id, {branch}, '{label}', NEW.id::text, coalesce(OLD.status, ''), coalesce(NEW.status, ''),
                            nullif(current_setting('aso.actor_id', true), '')::bigint, coalesce(current_setting('aso.reason', true), ''), NULL, now());
                END IF;
                RETURN NEW;"""
            c.execute(f"CREATE OR REPLACE FUNCTION {fn}() RETURNS trigger AS $$ BEGIN {body} END; $$ LANGUAGE plpgsql")
            c.execute(f"DROP TRIGGER IF EXISTS {trg} ON {t}")
            c.execute(f"CREATE TRIGGER {trg} BEFORE UPDATE ON {t} FOR EACH ROW EXECUTE FUNCTION {fn}()")


def covered_tables() -> set[str]:
    return {m._meta.db_table for m, _ in _tables()}


@contextmanager
def status_change(actor=None, reason: str = ""):
    """Wrap the save of a plain (non-workflow) document's status so its history row carries who and why."""
    with transaction.atomic(), connection.cursor() as c:
        c.execute("select set_config('aso.actor_id', %s, true), set_config('aso.reason', %s, true)",
                  [str(getattr(actor, "pk", "") or ""), (reason or "")[:500]])
        yield
