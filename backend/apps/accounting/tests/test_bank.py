# ruff: noqa: F811
"""Bank reconciliation: import checks, ordered statements, exact one-to-one matching, auto-match, booking a charge, finishing."""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import BankMatch
from apps.accounting.services import bank as svc
from apps.accounting.services.posting import JLine, post_entry
from apps.accounting.tests.conftest import boss, coa, period  # noqa: F401
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure

D = Decimal
pytestmark = pytest.mark.django_db
L = svc.StatementLineIn


def book(boss, company, coa, day, amount, key, other="4100"):
    """Put a ledger line on the bank account (1100): + is money in."""
    a = abs(D(amount))
    lines = [JLine(coa["1100"].pk, debit=a), JLine(coa[other].pk, credit=a)] if D(amount) > 0 else [JLine(coa[other].pk, debit=a), JLine(coa["1100"].pk, credit=a)]
    e = post_entry(actor=boss, company=company, branch=None, entry_date=day, source_type="test", source_id=key, lines=lines)
    return e.lines.unscoped().get(account_id=coa["1100"].pk)


def stmt(boss, company, coa, lines, opening="0", closing=None, key="s1", start=date(2026, 11, 1), end=date(2026, 11, 30)):
    total = sum((D(x.amount) for x in lines), D(0))
    return svc.import_statement(actor=boss, company=company, account=coa["1100"], reference="GTB Nov", period_start=start, period_end=end,
                                opening_balance=opening, closing_balance=closing if closing is not None else D(opening) + total, lines=lines, client_key=key)[0]


def sl(st, n):
    return st.lines.unscoped().get(line_no=n)


def test_a_statement_must_add_up_and_stay_inside_its_period(boss, company, coa, period):
    with pytest.raises(ValidationFailure) as e:
        stmt(boss, company, coa, [L(date(2026, 11, 5), D(100))], closing="150")
    assert e.value.code == "statement_does_not_add_up"
    with pytest.raises(ValidationFailure) as e:
        stmt(boss, company, coa, [L(date(2026, 12, 5), D(100))])
    assert e.value.code == "line_outside_period"
    for bad in ([], [L(date(2026, 11, 5), D(0))]):
        with pytest.raises(ValidationFailure):
            stmt(boss, company, coa, bad, closing="0")


def test_import_is_idempotent_and_rejects_a_changed_request_on_the_same_key(boss, company, coa, period):
    a = stmt(boss, company, coa, [L(date(2026, 11, 5), D(100))])
    b, created = svc.import_statement(actor=boss, company=company, account=coa["1100"], reference="GTB Nov", period_start=date(2026, 11, 1),
                                      period_end=date(2026, 11, 30), opening_balance="0", closing_balance="100", lines=[L(date(2026, 11, 5), D(100))], client_key="s1")
    assert a.pk == b.pk and not created
    with pytest.raises(Conflict) as e:
        stmt(boss, company, coa, [L(date(2026, 11, 6), D(100))])
    assert e.value.code == "idempotency_conflict"


def test_match_needs_the_same_amount_account_and_one_to_one(boss, company, coa, period):
    j100 = book(boss, company, coa, date(2026, 11, 5), "100", "a")
    j90 = book(boss, company, coa, date(2026, 11, 6), "90", "b")
    st = stmt(boss, company, coa, [L(date(2026, 11, 5), D(100)), L(date(2026, 11, 6), D(100))])
    with pytest.raises(ValidationFailure) as e:
        svc.match(actor=boss, line=sl(st, 1), journal_line_id=j90.pk)
    assert e.value.code == "amount_differs"
    svc.match(actor=boss, line=sl(st, 1), journal_line_id=j100.pk)
    with pytest.raises(Conflict) as e:
        svc.match(actor=boss, line=sl(st, 1), journal_line_id=j100.pk)
    assert e.value.code == "line_matched"
    with pytest.raises(Conflict) as e:
        svc.match(actor=boss, line=sl(st, 2), journal_line_id=j100.pk)
    assert e.value.code == "journal_line_matched"
    other = post_entry(actor=boss, company=company, branch=None, entry_date=date(2026, 11, 7), source_type="t", source_id="x",
                       lines=[JLine(coa["1200"].pk, debit=D(100)), JLine(coa["4100"].pk, credit=D(100))]).lines.unscoped().get(account_id=coa["1200"].pk)
    with pytest.raises(ValidationFailure) as e:
        svc.match(actor=boss, line=sl(st, 2), journal_line_id=other.pk)
    assert e.value.code == "wrong_account"


def test_money_out_matches_a_credit_and_an_unmatch_frees_both_sides(boss, company, coa, period):
    j = book(boss, company, coa, date(2026, 11, 8), "-40", "o", other="5100")
    st = stmt(boss, company, coa, [L(date(2026, 11, 8), D(-40))])
    svc.match(actor=boss, line=sl(st, 1), journal_line_id=j.pk)
    svc.unmatch(actor=boss, line=sl(st, 1))
    assert BankMatch.objects.unscoped().count() == 0
    with pytest.raises(Conflict):
        svc.unmatch(actor=boss, line=sl(st, 1))
    svc.match(actor=boss, line=sl(st, 1), journal_line_id=j.pk)


def test_auto_match_takes_the_unambiguous_and_leaves_the_rest(boss, company, coa, period):
    book(boss, company, coa, date(2026, 11, 5), "100", "a")  # one candidate for line 1
    book(boss, company, coa, date(2026, 11, 9), "70", "b")  # two statement lines want 70, one ledger line: ambiguous
    book(boss, company, coa, date(2026, 11, 20), "55", "c")  # too far from its line's date
    st = stmt(boss, company, coa, [L(date(2026, 11, 6), D(100)), L(date(2026, 11, 9), D(70)), L(date(2026, 11, 9), D(70)), L(date(2026, 11, 1), D(55))])
    assert svc.auto_match(actor=boss, statement=st, days=7) == 1
    assert svc.summary(st)["lines_unmatched"] == 3
    with pytest.raises(ValidationFailure):
        svc.auto_match(actor=boss, statement=st, days=-1)


def test_a_bank_charge_is_booked_from_the_statement_and_matched(boss, company, coa, period):
    st = stmt(boss, company, coa, [L(date(2026, 11, 28), D(-25), "SMS alert charge")])
    svc.book_line(actor=boss, line=sl(st, 1), counter_account=coa["5100"])
    s = svc.summary(st)
    assert s["lines_unmatched"] == 0 and s["difference"] == "0.0000" and s["book_balance"] == "-25.0000"
    with pytest.raises(Conflict):
        svc.book_line(actor=boss, line=sl(st, 1), counter_account=coa["5100"])


def test_booking_against_the_bank_account_itself_is_refused(boss, company, coa, period):
    st = stmt(boss, company, coa, [L(date(2026, 11, 28), D(-25))])
    with pytest.raises(ValidationFailure) as e:
        svc.book_line(actor=boss, line=sl(st, 1), counter_account=coa["1100"])
    assert e.value.code == "bad_counter_account"


def test_finishing_needs_every_line_matched_and_the_books_to_agree_with_the_bank(boss, company, coa, period):
    j = book(boss, company, coa, date(2026, 11, 5), "100", "a")
    book(boss, company, coa, date(2026, 11, 10), "30", "uncleared")  # in the books, not at the bank yet: allowed
    st = stmt(boss, company, coa, [L(date(2026, 11, 5), D(100))])
    with pytest.raises(Conflict) as e:
        svc.finish(actor=boss, statement=st)
    assert e.value.code == "lines_unmatched"
    svc.match(actor=boss, line=sl(st, 1), journal_line_id=j.pk)
    s = svc.summary(st)
    assert s["outstanding_total"] == "30.0000" and s["difference"] == "0.0000"
    assert svc.finish(actor=boss, statement=st).status == "reconciled"
    with pytest.raises(Conflict) as e:
        svc.unmatch(actor=boss, line=sl(st, 1))
    assert e.value.code == "statement_finished"


def test_the_books_disagreeing_with_the_bank_blocks_finishing(boss, company, coa, period):
    # The bank says it held 500 before this period; the books hold nothing that cleared. Lines match, balances still differ.
    j = book(boss, company, coa, date(2026, 11, 5), "100", "a")
    st = stmt(boss, company, coa, [L(date(2026, 11, 5), D(100))], opening="500")
    svc.match(actor=boss, line=sl(st, 1), journal_line_id=j.pk)
    assert svc.summary(st)["difference"] == "500.0000"
    with pytest.raises(Conflict) as e:
        svc.finish(actor=boss, statement=st)
    assert e.value.code == "balance_differs"


def test_statements_go_in_order_and_open_where_the_last_closed(boss, company, coa, period):
    j = book(boss, company, coa, date(2026, 11, 5), "100", "a")
    st = stmt(boss, company, coa, [L(date(2026, 11, 5), D(100))])
    with pytest.raises(Conflict) as e:
        stmt(boss, company, coa, [L(date(2026, 12, 5), D(10))], opening="100", key="s2", start=date(2026, 12, 1), end=date(2026, 12, 31))
    assert e.value.code == "previous_not_reconciled"
    svc.match(actor=boss, line=sl(st, 1), journal_line_id=j.pk)
    svc.finish(actor=boss, statement=st)
    with pytest.raises(Conflict) as e:
        stmt(boss, company, coa, [L(date(2026, 11, 30), D(10))], opening="100", key="s3", start=date(2026, 11, 30), end=date(2026, 12, 31))
    assert e.value.code == "statements_overlap"
    with pytest.raises(ValidationFailure) as e:
        stmt(boss, company, coa, [L(date(2026, 12, 5), D(10))], opening="90", key="s4", start=date(2026, 12, 1), end=date(2026, 12, 31))
    assert e.value.code == "opening_mismatch"
    assert stmt(boss, company, coa, [L(date(2026, 12, 5), D(10))], opening="100", key="s5", start=date(2026, 12, 1), end=date(2026, 12, 31)).opening_balance == D(100)


def test_without_permission_nothing_works(make_user, grant, roles, boss, company, coa, period):
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        svc.import_statement(actor=nobody, company=company, account=coa["1100"], reference="x", period_start=date(2026, 11, 1), period_end=date(2026, 11, 30),
                             opening_balance="0", closing_balance="1", lines=[L(date(2026, 11, 5), D(1))], client_key="z")
