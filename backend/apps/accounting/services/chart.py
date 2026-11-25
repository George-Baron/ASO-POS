"""Chart of accounts: create, edit and (all-or-nothing) CSV import."""

from __future__ import annotations

import csv
import io

from django.db import IntegrityError, transaction

from apps.accounting.models import Account, JournalLine
from apps.accounting.models.books import ACCOUNT_TYPES
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac

MANAGE = "accounting.account.manage"
TYPES = {t for t, _ in ACCOUNT_TYPES}
MAX_ROWS = 5000
_FALSE = {"false", "no", "0", "n"}
_TRUE = {"true", "yes", "1", "y"}


def _in_use(account: Account) -> bool:
    return JournalLine.objects.unscoped().filter(account=account).exists()


def _dup(e: IntegrityError):
    if "uniq_account_code_per_company" in str(e):
        return Conflict("An account with that code already exists.", code="duplicate_code")
    return None


def create_account(*, actor, company: Company, code: str, name: str, type: str, parent: Account | None = None,
                   is_postable: bool = True) -> Account:
    rbac.require_perm(actor, MANAGE, company.pk)
    code, name = (code or "").strip(), (name or "").strip()
    if not code:
        raise ValidationFailure("An account code is required.", code="code_required")
    if not name:
        raise ValidationFailure("An account name is required.", code="name_required")
    if type not in TYPES:
        raise ValidationFailure(f"Unknown account type {type!r}.", code="bad_account_type")
    if parent is not None:
        if parent.company_id != company.pk:
            raise ValidationFailure("Parent belongs to a different company.", code="company_mismatch")
        if parent.type != type:
            raise ValidationFailure("A child account must have its parent's type.", code="parent_type_mismatch")
        if _in_use(parent):
            raise Conflict("The parent account already has postings, so it cannot become a group.", code="account_in_use")
    try:
        with transaction.atomic():
            acct = Account.objects.unscoped().create(company=company, code=code, name=name, type=type, parent=parent,
                                                     is_postable=is_postable)
            if parent is not None and parent.is_postable:
                parent.is_postable = False
                parent.save(update_fields=["is_postable", "updated_at"])
            audit.record(action="accounting.account.create", actor=actor, obj=acct, after=audit.snapshot(acct))
    except IntegrityError as e:
        raise (_dup(e) or e) from e
    return acct


def update_account(*, actor, account: Account, **fields) -> Account:
    rbac.require_perm(actor, MANAGE, account.company_id)
    locked = set(fields) - {"name", "type", "is_active"}
    if locked:
        raise ValidationFailure(f"Cannot change: {', '.join(sorted(locked))}.", code="immutable_field")
    if "type" in fields and fields["type"] != account.type:
        if fields["type"] not in TYPES:
            raise ValidationFailure("Unknown account type.", code="bad_account_type")
        if _in_use(account):
            raise Conflict("This account has postings; its type cannot change.", code="account_in_use")
        if account.children.unscoped().exists():
            raise Conflict("Change the child accounts first.", code="has_children")
    before = audit.snapshot(account)
    with transaction.atomic():
        for k, v in fields.items():
            setattr(account, k, v)
        account.save()
        audit.record(action="accounting.account.update", actor=actor, obj=account, before=before, after=audit.snapshot(account))
    return account


def import_chart(*, actor, company: Company, csv_text: str) -> dict:
    """Import ``code,name,type,parent_code[,postable]``. The whole file is validated first; any problem refuses it all.
    Re-importing is idempotent: unchanged rows are left alone, renames are applied."""
    rbac.require_perm(actor, MANAGE, company.pk)
    reader = csv.DictReader(io.StringIO((csv_text or "").lstrip("﻿")))
    header = {(h or "").strip().lower() for h in (reader.fieldnames or [])}
    if not {"code", "name", "type"} <= header:
        raise ValidationFailure("The file needs the columns: code, name, type (parent_code and postable are optional).",
                                code="bad_header")
    rows = []
    for i, raw in enumerate(reader, start=2):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not any(r.values()):
            continue
        n = f"Row {i}: "
        if not r.get("code"):
            raise ValidationFailure(n + "code is required.", code="code_required")
        if not r.get("name"):
            raise ValidationFailure(n + "name is required.", code="name_required")
        if r.get("type", "").lower() not in TYPES:
            raise ValidationFailure(n + f"unknown type {r.get('type')!r}.", code="bad_account_type")
        rows.append({"code": r["code"], "name": r["name"], "type": r["type"].lower(), "parent": r.get("parent_code", ""),
                     "postable": r.get("postable", "").lower(), "row": i})
        if len(rows) > MAX_ROWS:
            raise ValidationFailure(f"At most {MAX_ROWS} accounts per import.", code="too_many_rows")
    if not rows:
        raise ValidationFailure("The file has no accounts.", code="bad_header")

    seen: dict[str, dict] = {}
    for r in rows:
        key = r["code"].lower()
        if key in seen:
            raise ValidationFailure(f"Row {r['row']}: code {r['code']} appears twice.", code="duplicate_code")
        seen[key] = r
    existing = {a.code.lower(): a for a in Account.objects.unscoped().filter(company=company)}
    for r in rows:
        if r["parent"]:
            pk = r["parent"].lower()
            if pk not in seen and pk not in existing:
                raise ValidationFailure(f"Row {r['row']}: parent {r['parent']} does not exist.", code="unknown_parent")
            ptype = seen[pk]["type"] if pk in seen else existing[pk].type
            if ptype != r["type"]:
                raise ValidationFailure(f"Row {r['row']}: {r['code']} must have its parent's type ({ptype}).",
                                        code="parent_type_mismatch")
    for r in rows:  # cycles among file rows
        node, hops = r, 0
        while node and node["parent"] and node["parent"].lower() in seen:
            node = seen[node["parent"].lower()]
            hops += 1
            if node is r or hops > len(rows):
                raise ValidationFailure(f"Row {r['row']}: {r['code']} is its own ancestor.", code="chart_cycle")
    parents = {r["parent"].lower() for r in rows if r["parent"]}
    for r in rows:
        r["is_group"] = r["code"].lower() in parents
        if r["postable"] in _TRUE and r["is_group"]:
            raise ValidationFailure(f"Row {r['row']}: {r['code']} has child accounts, so it cannot be postable.", code="group_postable")
        r["is_postable"] = False if r["is_group"] else (r["postable"] not in _FALSE)

    # parents before children
    ordered, placed = [], set()
    pending = list(rows)
    while pending:
        progress = [r for r in pending if not r["parent"] or r["parent"].lower() in placed or r["parent"].lower() not in seen]
        for r in progress:
            ordered.append(r)
            placed.add(r["code"].lower())
        pending = [r for r in pending if r not in progress]

    summary = {"created": 0, "updated": 0, "unchanged": 0}
    changed = []
    try:
        with transaction.atomic():
            by_code = dict(existing)
            for r in ordered:
                parent = by_code.get(r["parent"].lower()) if r["parent"] else None
                acct = existing.get(r["code"].lower())
                if acct is None:
                    acct = Account.objects.unscoped().create(company=company, code=r["code"], name=r["name"], type=r["type"],
                                                             parent=parent, is_postable=r["is_postable"])
                    by_code[r["code"].lower()] = acct
                    summary["created"] += 1
                    continue
                same = (acct.name, acct.type, acct.parent_id, acct.is_postable) == (r["name"], r["type"],
                                                                                    parent.pk if parent else None, r["is_postable"])
                if same:
                    summary["unchanged"] += 1
                    continue
                if _in_use(acct) and (acct.type != r["type"] or (acct.is_postable and not r["is_postable"])):
                    raise Conflict(f"Account {acct.code} has postings; its type or postable flag cannot change.",
                                   code="account_in_use")
                acct.name, acct.type, acct.parent, acct.is_postable = r["name"], r["type"], parent, r["is_postable"]
                acct.save()
                summary["updated"] += 1
                changed.append(acct.code)
            audit.record(action="accounting.chart.imported", actor=actor, obj=company,
                         extra={**summary, "updated_codes": changed[:50]})
    except IntegrityError as e:
        raise (_dup(e) or e) from e
    return summary
