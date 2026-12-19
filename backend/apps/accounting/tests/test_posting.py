"""The posting engine: balanced, immutable, idempotent, reversal-only (architecture §4.5, constraint C2)."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.accounting.models import JournalEntry, JournalLine, LedgerImmutable
from apps.accounting.selectors import reports
from apps.accounting.services import chart, periods, posting
from apps.accounting.tests.conftest import cr, dr
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent

pytestmark = pytest.mark.django_db
D = Decimal


def sale(coa, amount="100"):
    return [dr(coa["1100"], amount), cr(coa["4100"], amount)]


# --- the happy path ---------------------------------------------------------------------------------------------
def test_a_balanced_entry_is_posted_numbered_dated_into_its_period_and_audited(post, coa, period, company, branch_a):
    e = post([dr(coa["1100"], "115"), cr(coa["4100"], "100"), cr(coa["2100"], "15")])
    assert e.reference and e.period_id == period.pk and e.branch_id == branch_a.pk
    assert (e.total_debit, e.total_credit) == (D("115.0000"), D("115.0000")) and e.currency == company.base_currency
    assert JournalLine.objects.unscoped().filter(entry=e).count() == 3
    assert AuditEvent.objects.unscoped().filter(action="accounting.journal.posted", object_id=str(e.pk)).count() == 1


# --- balance and shape ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("lines_fn,code", [
    (lambda c: [dr(c["1100"], "100"), cr(c["4100"], "99.9999")], "unbalanced"),
    (lambda c: [dr(c["1100"], "100")], "too_few_lines"),
    (lambda c: [dr(c["1100"], "0"), cr(c["4100"], "0")], "empty_line"),
    (lambda c: [dr(c["1100"], "-5"), cr(c["4100"], "-5")], "bad_amount"),
    (lambda c: [dr(c["1100"], "1.00001"), cr(c["4100"], "1.00001")], "bad_amount"),
    (lambda c: [__import__("apps.accounting.services.posting", fromlist=["JLine"]).JLine(account_id=c["1100"].pk, debit=D(5), credit=D(5)),
                cr(c["4100"], "0.0001")], "both_sides"),
    (lambda c: [dr(c["1000"], "5"), cr(c["4100"], "5")], "account_not_postable"),
])
def test_bad_entries_are_refused(post, coa, period, lines_fn, code):
    with pytest.raises(ValidationFailure) as exc:
        post(lines_fn(coa))
    assert exc.value.code == code
    assert JournalEntry.objects.unscoped().count() == 0


def test_inactive_and_foreign_accounts_are_refused(post, coa, period, boss, other_company, make_user):
    chart.update_account(actor=boss, account=coa["5100"], is_active=False)
    with pytest.raises(ValidationFailure) as exc:
        post([dr(coa["5100"], "5"), cr(coa["1200"], "5")])
    assert exc.value.code == "account_inactive"
    root = make_user("root@x.com", is_superuser=True)
    foreign = chart.create_account(actor=root, company=other_company, code="9", name="F", type="asset")
    with pytest.raises(ValidationFailure) as exc:
        post([dr(foreign, "5"), cr(coa["1200"], "5")])
    assert exc.value.code == "account_company_mismatch"


def test_missing_source_reference_is_refused(post, coa, period):
    with pytest.raises(ValidationFailure) as exc:
        post(sale(coa), source_id="  ")
    assert exc.value.code == "source_required"


# --- periods ---------------------------------------------------------------------------------------------------
def test_no_period_or_a_closed_period_blocks_posting(post, coa, period, boss, reopen_ok):
    with pytest.raises(ValidationFailure) as exc:
        post(sale(coa), entry_date=date(2027, 3, 1))
    assert exc.value.code == "no_period"
    periods.close_period(actor=boss, period=period)
    with pytest.raises(Conflict) as exc:
        post(sale(coa))
    assert exc.value.code == "period_closed"
    reopen_ok(period)
    periods.reopen_period(actor=boss, period=period, reason="correction")
    assert post(sale(coa)).pk


# --- idempotency -----------------------------------------------------------------------------------------------
def test_replaying_a_posting_ten_times_gives_one_journal(post, coa, period):
    results = [post(sale(coa), source_type="sale", source_id="S-1") for _ in range(10)]
    assert len({e.pk for e in results}) == 1
    assert JournalEntry.objects.unscoped().filter(source_type="sale", source_id="S-1").count() == 1
    assert JournalLine.objects.unscoped().count() == 2
    assert AuditEvent.objects.unscoped().filter(action="accounting.journal.posted").count() == 1


def test_same_key_with_different_content_is_refused(post, coa, period):
    post(sale(coa, "100"), source_type="sale", source_id="S-2")
    with pytest.raises(Conflict) as exc:
        post(sale(coa, "101"), source_type="sale", source_id="S-2")
    assert exc.value.code == "idempotency_mismatch"


def test_one_document_can_post_several_kinds(post, coa, period):
    a = post(sale(coa), source_type="sale", source_id="S-3", posting_kind="revenue")
    b = post([dr(coa["5100"], "60"), cr(coa["1200"], "60")], source_type="sale", source_id="S-3", posting_kind="cost")
    assert a.pk != b.pk


# --- immutability ----------------------------------------------------------------------------------------------
def test_posted_rows_cannot_be_changed_through_the_orm(post, coa, period):
    e = post(sale(coa))
    e.memo = "x"
    with pytest.raises(LedgerImmutable):
        e.save()
    with pytest.raises(LedgerImmutable):
        e.delete()
    with pytest.raises(LedgerImmutable):
        JournalLine.objects.unscoped().update(debit=1)
    with pytest.raises(LedgerImmutable):
        JournalEntry.objects.unscoped().all().delete()


@pytest.mark.parametrize("table", ["accounting_journalentry", "accounting_journalline"])
def test_database_rejects_updates_and_deletes(post, coa, period, table):
    post(sale(coa))
    with pytest.raises(DatabaseError), connection.cursor() as c:
        c.execute(f"UPDATE {table} SET id = id")
    with pytest.raises(DatabaseError), connection.cursor() as c:
        c.execute(f"DELETE FROM {table}")


def test_database_refuses_an_unbalanced_entry_even_when_the_service_is_bypassed(post, coa, period, company, boss):
    e = post(sale(coa))
    with pytest.raises(DatabaseError), transaction.atomic():
        JournalLine.objects.unscoped().create(entry=e, line_no=9, account=coa["1100"], debit=D(5), credit=D(0))
        with connection.cursor() as c:
            c.execute("SET CONSTRAINTS ALL IMMEDIATE")  # what COMMIT would do


# --- reversal --------------------------------------------------------------------------------------------------
def test_reversal_mirrors_the_entry_and_nets_the_books_to_zero(post, coa, period, boss, company):
    e = post(sale(coa, "100"), source_type="sale", source_id="S-9")
    r = posting.reverse_entry(actor=boss, entry=e, reason="sale voided", entry_date=date(2026, 11, 16))
    assert r.reverses_id == e.pk and r.source_type == "journal_reversal"
    mirrored = {(ln.account_id, ln.debit, ln.credit) for ln in JournalLine.objects.unscoped().filter(entry=r)}
    assert mirrored == {(coa["1100"].pk, D(0), D(100)), (coa["4100"].pk, D(100), D(0))}
    assert all(row["debit"] == row["credit"] for row in reports.trial_balance(boss, company.pk, as_of=date(2026, 11, 30))["rows"])
    JournalEntry.objects.unscoped().get(pk=e.pk)  # the original is untouched
    assert AuditEvent.objects.unscoped().filter(action="accounting.journal.reversed").count() == 1


def test_reverse_once_and_never_a_reversal(post, coa, period, boss):
    e = post(sale(coa))
    r = posting.reverse_entry(actor=boss, entry=e, reason="x")
    with pytest.raises(Conflict) as exc:
        posting.reverse_entry(actor=boss, entry=e, reason="again")
    assert exc.value.code == "already_reversed"
    with pytest.raises(Conflict) as exc:
        posting.reverse_entry(actor=boss, entry=r, reason="undo")
    assert exc.value.code == "cannot_reverse_reversal"
    with pytest.raises(ValidationFailure):
        posting.reverse_entry(actor=boss, entry=e, reason="")


def test_a_reversal_must_land_in_an_open_period(post, coa, period, boss):
    e = post(sale(coa))
    periods.close_period(actor=boss, period=period)
    with pytest.raises(Conflict) as exc:
        posting.reverse_entry(actor=boss, entry=e, reason="late", entry_date=date(2026, 11, 20))
    assert exc.value.code == "period_closed"
    periods.create_period(actor=boss, company=e.company, name="2026-12", start=date(2026, 12, 1), end=date(2026, 12, 31))
    assert posting.reverse_entry(actor=boss, entry=e, reason="late", entry_date=date(2026, 12, 2)).period.name == "2026-12"


# --- permissions and scope ---------------------------------------------------------------------------------------
def test_posting_needs_the_permission_in_that_branch(post, coa, period, make_user, roles, grant, company, branch_a, branch_b):
    clerk = grant(make_user("c@x.com"), roles["journal_poster"], company, branch_a).user
    assert post(sale(coa), actor=clerk).pk
    with pytest.raises(PermissionFailure):
        post(sale(coa), actor=clerk, branch=branch_b)
    with pytest.raises(PermissionFailure):
        post(sale(coa), actor=make_user("n@x.com"))


def test_branch_staff_see_only_their_branchs_entries_and_head_office_entries_need_company_wide_access(
        post, coa, period, make_user, roles, grant, company, branch_a, branch_b, boss):
    ea = post(sale(coa), branch=branch_a)
    eb = post(sale(coa), branch=branch_b)
    eh = post(sale(coa), branch=None)
    a = grant(make_user("a@x.com"), roles["journal_poster"], company, branch_a).user
    assert {e.pk for e in JournalEntry.objects.for_user(a)} == {ea.pk}
    assert {e.pk for e in JournalEntry.objects.for_user(boss)} == {ea.pk, eb.pk, eh.pk}


# --- trial balance and properties ---------------------------------------------------------------------------------
def test_trial_balance_totals_agree_and_respect_dates(post, coa, period, boss, company):
    post([dr(coa["1100"], "115"), cr(coa["4100"], "100"), cr(coa["2100"], "15")], entry_date=date(2026, 11, 3))
    post([dr(coa["5100"], "60"), cr(coa["1200"], "60")], entry_date=date(2026, 11, 20))
    tb = reports.trial_balance(boss, company.pk, as_of=date(2026, 11, 10))
    assert tb["total_debit"] == tb["total_credit"] == D("115.0000")
    full = reports.trial_balance(boss, company.pk, as_of=date(2026, 11, 30))
    assert full["total_debit"] == full["total_credit"] == D("175.0000")


AMT = st.integers(1, 10_000).map(lambda n: D(n) / D(100))
ENTRY = st.tuples(st.sampled_from(["post", "reverse"]), st.integers(0, 4), st.integers(0, 4), AMT, AMT, st.integers(0, 30))


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=st.lists(ENTRY, min_size=1, max_size=20))
def test_debits_always_equal_credits_for_any_sequence_of_postings_and_reversals(ops, post, coa, period, boss, company):
    postable = [coa[c] for c in ("1100", "1200", "2100", "4100", "5100")]
    posted = []
    with transaction.atomic():
        for kind, i, j, a, b, pick in ops:
            try:
                if kind == "post":
                    # a split entry: one debit, two credits that sum to it (or an unbalanced attempt when i == j)
                    posted.append(post([dr(postable[i], a + b), cr(postable[j], a), cr(postable[(j + 1) % 5], b)]))
                elif posted:
                    posting.reverse_entry(actor=boss, entry=posted[pick % len(posted)], reason="p")
            except (Conflict, ValidationFailure):
                pass
            tb = reports.trial_balance(boss, company.pk, as_of=date(2026, 11, 30))
            assert tb["total_debit"] == tb["total_credit"]
            for e in JournalEntry.objects.unscoped().filter(company=company):
                assert e.total_debit == e.total_credit
                lines = JournalLine.objects.unscoped().filter(entry=e)
                assert sum(ln.debit for ln in lines) == sum(ln.credit for ln in lines) == e.total_debit
        transaction.set_rollback(True)
