"""Bank reconciliation.

A statement (one bank account, one period) is entered with its opening and closing balances and its lines; the lines must add up
to closing minus opening. Statements for an account go in order: the next one starts after the last one ended, and only once the
last one is reconciled, and its opening balance equals the last closing balance. Each line is matched one-to-one to a ledger line
of that account with exactly the same amount (money in = debit). A line the books do not have yet (a bank charge, interest) is
booked from here: that posts a journal entry against a chosen account and matches it. A statement is finished only when every line
is matched and the cleared book balance equals the statement's closing balance. Matches can be undone until the statement is finished.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounting.models import Account, BankMatch, BankStatement, BankStatementLine, JournalLine
from apps.accounting.services.posting import JLine, post_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac

VIEW, RECONCILE = "accounting.bank.view", "accounting.bank.reconcile"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)
MAX_LINES = 2000


@dataclass(frozen=True)
class StatementLineIn:
    txn_date: date
    amount: Decimal  # + money in, - money out
    description: str = ""
    reference: str = ""


def _dec(v, label: str) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code="bad_number") from None
    if not d.is_finite() or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code="bad_number")
    return d


def _bank_account(company: Company, account: Account):
    if account.company_id != company.pk or account.type != "asset" or not account.is_postable or not account.is_active:
        raise ValidationFailure("Pick an active, postable cash or bank (asset) account of this company.", code="bad_bank_account")


def signed(jl: JournalLine) -> Decimal:
    return jl.debit - jl.credit


def _matched_ids():
    return BankMatch.objects.unscoped().values("journal_line_id")


def import_statement(*, actor, company: Company, account: Account, reference: str, period_start: date, period_end: date,
                     opening_balance, closing_balance, lines: list[StatementLineIn], client_key: str) -> tuple[BankStatement, bool]:
    rbac.require_company_perm(actor, RECONCILE, company.pk)
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("A client key of 1 to 64 characters is required.", code="client_key_required")
    ref = (reference or "").strip()
    if not ref:
        raise ValidationFailure("Give the statement a reference (for example the bank and month).", code="reference_required")
    _bank_account(company, account)
    if period_end < period_start:
        raise ValidationFailure("The statement cannot end before it starts.", code="bad_period")
    if not lines:
        raise ValidationFailure("A statement needs at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per statement.", code="too_many_lines")
    opening, closing = _dec(opening_balance, "Opening balance"), _dec(closing_balance, "Closing balance")
    clean = []
    for i, ln in enumerate(lines, 1):
        amt = _dec(ln.amount, f"Line {i}: amount")
        if amt == 0:
            raise ValidationFailure(f"Line {i}: the amount cannot be zero.", code="zero_line")
        if not (period_start <= ln.txn_date <= period_end):
            raise ValidationFailure(f"Line {i}: the date is outside the statement period.", code="line_outside_period")
        clean.append(StatementLineIn(ln.txn_date, amt, (ln.description or "").strip()[:300], (ln.reference or "").strip()[:100]))
    total = sum((c.amount for c in clean), ZERO)
    if opening + total != closing:
        raise ValidationFailure(f"The lines add up to {total:f}, but the closing balance less the opening balance is {closing - opening:f}.",
                                code="statement_does_not_add_up", extra={"lines_total": str(total), "expected": str(closing - opening)})
    h = hashlib.sha256(json.dumps([account.pk, ref, str(period_start), str(period_end), str(opening), str(closing),
                                   [[str(c.txn_date), str(c.amount), c.description, c.reference] for c in clean]]).encode()).hexdigest()
    ex = BankStatement.objects.unscoped().filter(company=company, client_key=key).first()
    if ex is not None:
        if ex.request_hash != h:
            raise Conflict("This client key was already used for a different statement.", code="idempotency_conflict")
        return ex, False
    try:
        with transaction.atomic():
            Account.objects.unscoped().select_for_update().get(pk=account.pk)  # one statement at a time per account
            prev = BankStatement.objects.unscoped().filter(company=company, account=account).order_by("-period_end", "-pk").first()
            if prev is not None:
                if prev.status != "reconciled":
                    raise Conflict(f"Statement {prev.reference} for this account is not reconciled yet. Finish it first.", code="previous_not_reconciled")
                if period_start <= prev.period_end:
                    raise Conflict(f"This statement overlaps {prev.reference}, which ends {prev.period_end}.", code="statements_overlap")
                if opening != prev.closing_balance:
                    raise ValidationFailure(f"The opening balance must equal the last closing balance ({prev.closing_balance:f}).",
                                            code="opening_mismatch", extra={"expected": str(prev.closing_balance)})
            st = BankStatement.objects.unscoped().create(
                company=company, account=account, reference=ref[:100], period_start=period_start, period_end=period_end, opening_balance=opening,
                closing_balance=closing, client_key=key, request_hash=h, created_by=actor)
            BankStatementLine.objects.unscoped().bulk_create([
                BankStatementLine(company=company, statement=st, line_no=i, txn_date=c.txn_date, description=c.description, reference=c.reference, amount=c.amount)
                for i, c in enumerate(clean, 1)])
            audit.record(action="accounting.bank_statement.imported", actor=actor, obj=st,
                         extra={"account": account.code, "lines": len(clean), "closing": str(closing)})
            return st, True
    except IntegrityError as e:
        if "uniq_bankstmt_client_key" in str(e) and (ex := BankStatement.objects.unscoped().filter(company=company, client_key=key).first()):
            return ex, False
        raise


def candidates(line: BankStatementLine, *, days: int | None = None):
    """Unmatched ledger lines on the statement's account with exactly this line's amount, dated up to the statement's end."""
    st = line.statement
    qs = JournalLine.objects.unscoped().filter(entry__company_id=st.company_id, account_id=st.account_id, entry__entry_date__lte=st.period_end) \
        .exclude(pk__in=_matched_ids())
    qs = qs.filter(debit=line.amount, credit=0) if line.amount > 0 else qs.filter(credit=-line.amount, debit=0)
    out = list(qs.select_related("entry").order_by("entry__entry_date", "pk")[:50])
    if days is not None:
        out = [j for j in out if abs((j.entry.entry_date - line.txn_date).days) <= days]
    return out


def _open_statement(statement_id: int) -> BankStatement:
    st = BankStatement.objects.unscoped().select_for_update().get(pk=statement_id)
    if st.status != "open":
        raise Conflict("This statement is already reconciled.", code="statement_finished")
    return st


def match(*, actor, line: BankStatementLine, journal_line_id: int) -> BankMatch:
    rbac.require_company_perm(actor, RECONCILE, line.company_id)
    with transaction.atomic():
        st = _open_statement(line.statement_id)
        if BankMatch.objects.unscoped().filter(line=line).exists():
            raise Conflict("This statement line is already matched.", code="line_matched")
        jl = JournalLine.objects.unscoped().select_related("entry").filter(pk=journal_line_id, entry__company_id=st.company_id).first()
        if jl is None or jl.account_id != st.account_id:
            raise ValidationFailure("That ledger line is not on this statement's bank account.", code="wrong_account")
        if signed(jl) != line.amount:
            raise ValidationFailure(f"The amounts differ: statement {line.amount:f}, books {signed(jl):f}.", code="amount_differs")
        if jl.entry.entry_date > st.period_end:
            raise ValidationFailure("That ledger line is dated after the statement ends.", code="after_statement")
        if BankMatch.objects.unscoped().filter(journal_line=jl).exists():
            raise Conflict("That ledger line is already matched to another statement line.", code="journal_line_matched")
        m = BankMatch.objects.unscoped().create(company_id=st.company_id, line=line, journal_line=jl, matched_by=actor)
        audit.record(action="accounting.bank_match.created", actor=actor, obj=m, extra={"line": line.pk, "journal_line": jl.pk, "amount": str(line.amount)})
    return m


def unmatch(*, actor, line: BankStatementLine) -> None:
    rbac.require_company_perm(actor, RECONCILE, line.company_id)
    with transaction.atomic():
        _open_statement(line.statement_id)
        m = BankMatch.objects.unscoped().filter(line=line).first()
        if m is None:
            raise Conflict("This statement line is not matched.", code="line_not_matched")
        audit.record(action="accounting.bank_match.removed", actor=actor, obj=m, extra={"line": line.pk, "journal_line": m.journal_line_id})
        m.delete()


def auto_match(*, actor, statement: BankStatement, days: int = 7) -> int:
    """Match each unmatched line that has exactly one same-amount ledger line within ``days`` of its date, and where no other
    unmatched line wants that ledger line. Anything ambiguous is left for a person."""
    rbac.require_company_perm(actor, RECONCILE, statement.company_id)
    if not isinstance(days, int) or isinstance(days, bool) or not 0 <= days <= 90:
        raise ValidationFailure("Days must be 0 to 90.", code="bad_days")
    with transaction.atomic():
        st = _open_statement(statement.pk)
        todo = [ln for ln in BankStatementLine.objects.unscoped().filter(statement=st).order_by("line_no") if not BankMatch.objects.unscoped().filter(line=ln).exists()]
        wants: dict[int, list[BankStatementLine]] = {}
        pick: dict[int, JournalLine] = {}
        for ln in todo:
            cs = candidates(ln, days=days)
            if len(cs) == 1:
                pick[ln.pk] = cs[0]
                wants.setdefault(cs[0].pk, []).append(ln)
        n = 0
        for ln in todo:
            jl = pick.get(ln.pk)
            if jl is not None and len(wants[jl.pk]) == 1:
                match(actor=actor, line=ln, journal_line_id=jl.pk)
                n += 1
        audit.record(action="accounting.bank_statement.auto_matched", actor=actor, obj=st, extra={"matched": n, "days": days})
    return n


def book_line(*, actor, line: BankStatementLine, counter_account: Account, memo: str = "") -> BankMatch:
    """The bank shows something the books do not (a charge, interest). Post it against ``counter_account`` and match it."""
    rbac.require_company_perm(actor, RECONCILE, line.company_id)
    with transaction.atomic():
        st = _open_statement(line.statement_id)
        if BankMatch.objects.unscoped().filter(line=line).exists():
            raise Conflict("This statement line is already matched.", code="line_matched")
        ca = counter_account
        if ca.company_id != st.company_id or not ca.is_postable or not ca.is_active or ca.pk == st.account_id:
            raise ValidationFailure("Pick a different, active, postable account of this company.", code="bad_counter_account")
        company = Company.objects.unscoped().get(pk=st.company_id)
        text = (memo or line.description or "Bank statement line").strip()[:200]
        amt = abs(line.amount)
        lines = ([JLine(st.account_id, debit=amt, description=text), JLine(ca.pk, credit=amt, description=text)] if line.amount > 0
                 else [JLine(ca.pk, debit=amt, description=text), JLine(st.account_id, credit=amt, description=text)])
        entry = post_entry(actor=actor, company=company, branch=None, entry_date=line.txn_date, source_type="bank_statement_line",
                           source_id=str(line.pk), memo=text, lines=lines)
        jl = JournalLine.objects.unscoped().get(entry=entry, account_id=st.account_id)
        return match(actor=actor, line=line, journal_line_id=jl.pk)


def summary(statement: BankStatement) -> dict:
    """Where the reconciliation stands: lines left to match, ledger items the bank has not shown, and the cleared-balance check."""
    st = statement
    lines = list(BankStatementLine.objects.unscoped().filter(statement=st).order_by("line_no"))
    matched = {m.line_id: m for m in BankMatch.objects.unscoped().filter(line__statement=st)}
    unmatched = [ln for ln in lines if ln.pk not in matched]
    ledger = JournalLine.objects.unscoped().filter(entry__company_id=st.company_id, account_id=st.account_id, entry__entry_date__lte=st.period_end)
    book_balance = (ledger.aggregate(d=Sum("debit"), c=Sum("credit")))
    book = (book_balance["d"] or ZERO) - (book_balance["c"] or ZERO)
    outstanding_qs = ledger.exclude(pk__in=_matched_ids()).select_related("entry").order_by("entry__entry_date", "pk")
    outstanding = [{"journal_line": j.pk, "date": j.entry.entry_date, "reference": j.entry.reference, "description": j.description or j.entry.memo,
                    "amount": str(signed(j))} for j in outstanding_qs[:500]]
    out_total = sum((signed(j) for j in outstanding_qs), ZERO)
    cleared = book - out_total
    return {"statement": st.pk, "status": st.status, "closing_balance": str(st.closing_balance), "book_balance": str(book),
            "outstanding_in_books": outstanding, "outstanding_total": str(out_total), "cleared_book_balance": str(cleared),
            "difference": str(st.closing_balance - cleared), "lines_total": len(lines), "lines_unmatched": len(unmatched),
            "unmatched_lines": [ln.pk for ln in unmatched]}


def finish(*, actor, statement: BankStatement) -> BankStatement:
    rbac.require_company_perm(actor, RECONCILE, statement.company_id)
    with transaction.atomic():
        st = _open_statement(statement.pk)
        s = summary(st)
        if s["lines_unmatched"]:
            raise Conflict(f"{s['lines_unmatched']} statement line(s) are not matched yet.", code="lines_unmatched", extra={"unmatched": s["lines_unmatched"]})
        if Decimal(s["difference"]) != 0:
            raise Conflict(f"The books and the bank still differ by {s['difference']}: cleared book balance {s['cleared_book_balance']}, "
                           f"statement closing {s['closing_balance']}.", code="balance_differs", extra={"difference": s["difference"]})
        st.status, st.reconciled_by, st.reconciled_at = "reconciled", actor, timezone.now()
        st.save(update_fields=["status", "reconciled_by", "reconciled_at", "updated_at"])
        audit.record(action="accounting.bank_statement.reconciled", actor=actor, obj=st, extra={"closing": str(st.closing_balance)})
    return st
