"""The posting engine: the only way money moves (architecture §4.5, constraint C2).

``post_entry`` validates, then in ONE transaction inserts an immutable, balanced ``JournalEntry`` with its lines. It is
idempotent on ``(company, source_type, source_id, posting_kind)``. Corrections are ``reverse_entry``: a mirrored entry
linked to the original, never an edit or delete. Amounts are in the company's base currency.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.accounting.models import Account, JournalEntry, JournalLine
from apps.accounting.services import periods
from apps.core import events
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac

POST = "accounting.journal.post"
REVERSE = "accounting.journal.reverse"
JOURNAL_POSTED = "accounting.journal_posted"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)


@dataclass(frozen=True)
class JLine:
    account_id: int
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str = ""


def _amount(value, n: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(n + "amount must be a number.", code="bad_amount") from None
    if not d.is_finite() or d < 0 or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(n + "amounts must be zero or positive with at most 4 decimals.", code="bad_amount")
    return d


def _clean(lines: list[JLine]) -> list[JLine]:
    if len(lines) < 2:
        raise ValidationFailure("A journal entry needs at least two lines.", code="too_few_lines")
    out = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        d, c = _amount(ln.debit, n), _amount(ln.credit, n)
        if d > 0 and c > 0:
            raise ValidationFailure(n + "a line is either a debit or a credit, not both.", code="both_sides")
        if d == 0 and c == 0:
            raise ValidationFailure(n + "a line needs an amount.", code="empty_line")
        out.append(JLine(ln.account_id, d, c, (ln.description or "")[:255]))
    total_d, total_c = sum((ln.debit for ln in out), ZERO), sum((ln.credit for ln in out), ZERO)
    if total_d != total_c:
        raise ValidationFailure(f"Entry does not balance: debits {total_d:f}, credits {total_c:f}.", code="unbalanced",
                                extra={"debit": str(total_d), "credit": str(total_c)})
    return out


def _hash(kind: str, branch_id, entry_date: date, lines: list[JLine]) -> str:
    payload = [kind, branch_id, entry_date.isoformat(), [[ln.account_id, f"{ln.debit:.4f}", f"{ln.credit:.4f}", ln.description] for ln in lines]]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def _existing(company_id, source_type, source_id, kind, h):
    ex = JournalEntry.objects.unscoped().filter(company_id=company_id, source_type=source_type, source_id=source_id,
                                                posting_kind=kind).first()
    if ex is not None and ex.request_hash != h:
        raise Conflict("This document was already posted with different content.", code="idempotency_mismatch")
    return ex


def _open_period(company_id: int, on: date):
    p = periods.find_period(company_id, on)
    if p is None:
        raise ValidationFailure(f"No fiscal period covers {on.isoformat()}.", code="no_period")
    if p.status != "open":
        raise Conflict(f"Fiscal period {p.name} is closed.", code="period_closed")
    return p


def post_entry(*, actor, company: Company, branch: Branch | None, entry_date: date, source_type: str, source_id,
               lines: list[JLine], posting_kind: str = "main", memo: str = "") -> JournalEntry:
    source_type, source_id = (source_type or "").strip(), str(source_id or "").strip()
    if not source_type or not source_id:
        raise ValidationFailure("Every journal entry needs the reference of the document that caused it.", code="source_required")
    rbac.require_perm(actor, POST, company.pk, branch.pk if branch else None)
    lines = _clean(lines)
    h = _hash(posting_kind, branch.pk if branch else None, entry_date, lines)
    if (ex := _existing(company.pk, source_type, source_id, posting_kind, h)) is not None:
        return ex
    try:
        with transaction.atomic():
            return _insert(actor, company, branch, entry_date, source_type, source_id, posting_kind, h, lines, memo, None)
    except IntegrityError as e:
        if "uniq_journal_per_source" in str(e) and (ex := _existing(company.pk, source_type, source_id, posting_kind, h)):
            return ex  # a concurrent identical request won the race
        raise


def _insert(actor, company, branch, entry_date, source_type, source_id, kind, h, lines, memo, reverses) -> JournalEntry:
    period = _open_period(company.pk, entry_date)
    accounts = {a.pk: a for a in Account.objects.unscoped().filter(pk__in={ln.account_id for ln in lines})}
    for ln in lines:
        a = accounts.get(ln.account_id)
        if a is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        if a.company_id != company.pk:
            raise ValidationFailure(f"Account {a.code} belongs to a different company.", code="account_company_mismatch")
        if not a.is_active:
            raise ValidationFailure(f"Account {a.code} is inactive.", code="account_inactive")
        if not a.is_postable:
            raise ValidationFailure(f"Account {a.code} is a group and cannot be posted to.", code="account_not_postable")
    total = sum((ln.debit for ln in lines), ZERO)
    entry = JournalEntry.objects.unscoped().create(
        company=company, branch=branch, reference=numbering.allocate(company=company, doc_type="journal", branch=branch),
        entry_date=entry_date, period=period, source_type=source_type, source_id=source_id, posting_kind=kind,
        request_hash=h, memo=memo[:500], currency=company.base_currency, total_debit=total, total_credit=total,
        reverses=reverses, created_by=actor)
    JournalLine.objects.unscoped().bulk_create([
        JournalLine(entry=entry, line_no=i, account_id=ln.account_id, debit=ln.debit, credit=ln.credit, description=ln.description)
        for i, ln in enumerate(lines, 1)])
    audit.record(action="accounting.journal.posted", actor=actor, obj=entry,
                 after={"reference": entry.reference, "source_type": source_type, "source_id": source_id,
                        "total": str(total), "lines": len(lines)})
    events.emit(JOURNAL_POSTED, {"entry_id": entry.pk, "company_id": company.pk, "branch_id": branch.pk if branch else None,
                                 "source_type": source_type, "source_id": source_id})
    return entry


def reverse_entry(*, actor, entry: JournalEntry, reason: str, entry_date: date | None = None) -> JournalEntry:
    """Post the mirror image of ``entry`` (default: same date; pass a later date if that period is closed)."""
    rbac.require_perm(actor, REVERSE, entry.company_id, entry.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse a journal entry.", code="reason_required")
    if entry.reverses_id is not None:
        raise Conflict("A reversal cannot itself be reversed; post a new entry instead.", code="cannot_reverse_reversal")
    with transaction.atomic():
        JournalEntry.objects.unscoped().select_for_update().get(pk=entry.pk)
        if JournalEntry.objects.unscoped().filter(reverses=entry).exists():
            raise Conflict("This entry has already been reversed.", code="already_reversed")
        orig = list(JournalLine.objects.unscoped().filter(entry=entry).order_by("line_no"))
        mirrored = [JLine(ln.account_id, ln.credit, ln.debit, ln.description) for ln in orig]
        on = entry_date or entry.entry_date
        h = hashlib.sha256(f"reversal:{entry.pk}".encode()).hexdigest()
        rev = _insert(actor, Company.objects.unscoped().get(pk=entry.company_id),
                      Branch.objects.unscoped().get(pk=entry.branch_id) if entry.branch_id else None, on,
                      "journal_reversal", str(entry.pk), "main", h, mirrored, reason.strip(), entry)
        audit.record(action="accounting.journal.reversed", actor=actor, obj=entry,
                     extra={"reason": reason.strip()[:500], "reversal": rev.reference, "original": entry.reference})
        return rev


def post_manual(*, actor, company: Company, branch: Branch | None, entry_date: date, memo: str, lines: list[JLine], client_key: str) -> JournalEntry:
    """A journal typed by a person. It must balance (the engine refuses it otherwise), needs a memo, and the same client key twice gives the same entry."""
    if not (memo or "").strip():
        raise ValidationFailure("A manual journal needs a memo saying why.", code="memo_required")
    if not (client_key or "").strip():
        raise ValidationFailure("A manual journal needs a client key.", code="source_required")
    return post_entry(actor=actor, company=company, branch=branch, entry_date=entry_date, source_type="manual", source_id=client_key.strip()[:64], memo=memo.strip(), lines=lines)
