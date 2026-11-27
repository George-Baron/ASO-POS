# ruff: noqa: F811
"""Financial statements, the year-end close, and what blocks a period from closing."""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import BankStatement
from apps.accounting.selectors import statements as st
from apps.accounting.services import periods, yearend
from apps.accounting.services.posting import reverse_entry
from apps.accounting.tests.conftest import boss, coa, cr, dr, period, post  # noqa: F401
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure

D = Decimal
pytestmark = pytest.mark.django_db
NOV = (date(2026, 11, 1), date(2026, 11, 30))


@pytest.fixture
def books(post, coa, period):
    post([dr(coa["1100"], 5000), cr(coa["3000"], 5000)], entry_date=date(2026, 11, 1), branch=None)  # capital in
    post([dr(coa["1100"], 1000), cr(coa["4100"], 1000)], entry_date=date(2026, 11, 10), branch=None)  # a sale
    post([dr(coa["5100"], 400), cr(coa["1200"], 400)], entry_date=date(2026, 11, 10), branch=None)    # its cost
    return coa


def test_income_statement_shows_income_less_expenses(boss, company, books):
    r = st.income_statement(boss, company.pk, start=NOV[0], end=NOV[1])
    assert (r["total_income"], r["total_expenses"], r["net_income"]) == (D(1000), D(400), D(600))
    assert [(x["code"], x["amount"]) for x in r["income"]] == [("4100", D(1000))]


def test_the_range_limits_the_income_statement(boss, company, books):
    r = st.income_statement(boss, company.pk, start=date(2026, 11, 11), end=NOV[1])
    assert r["net_income"] == 0 and r["income"] == [] and r["expenses"] == []
    with pytest.raises(ValidationFailure):
        st.income_statement(boss, company.pk, start=NOV[1], end=NOV[0])


def test_balance_sheet_balances_with_current_earnings_before_the_close(boss, company, books):
    b = st.balance_sheet(boss, company.pk, as_of=NOV[1])
    assert b["balanced"] and b["current_earnings"] == D(600)
    assert (b["total_assets"], b["total_liabilities"], b["total_equity"]) == (D(5600), D(0), D(5600))
    early = st.balance_sheet(boss, company.pk, as_of=date(2026, 11, 5))
    assert early["balanced"] and early["total_assets"] == D(5000) and early["current_earnings"] == 0


def test_year_end_close_moves_profit_to_retained_earnings_and_keeps_both_statements_right(boss, company, books):
    e = yearend.close_year(actor=boss, company=company, start=NOV[0], end=NOV[1], retained_earnings=books["3000"])
    assert e.entry_date == NOV[1] and e.total_debit == e.total_credit == D(1000)
    b = st.balance_sheet(boss, company.pk, as_of=NOV[1])
    assert b["balanced"] and b["current_earnings"] == 0 and b["total_equity"] == D(5600)
    assert {x["code"]: x["amount"] for x in b["equity"]} == {"3000": D(5600)}
    r = st.income_statement(boss, company.pk, start=NOV[0], end=NOV[1])
    assert r["net_income"] == D(600)  # a closed year still shows its profit


def test_a_loss_debits_retained_earnings(post, boss, company, coa, period):
    post([dr(coa["5100"], 300), cr(coa["1100"], 300)], entry_date=date(2026, 11, 3), branch=None)
    e = yearend.close_year(actor=boss, company=company, start=NOV[0], end=NOV[1], retained_earnings=coa["3000"])
    ln = {x.account_id: x for x in e.lines.unscoped().all()}
    assert ln[coa["3000"].pk].debit == D(300)
    assert st.balance_sheet(boss, company.pk, as_of=NOV[1])["balanced"]


def test_close_year_refuses_a_second_close_until_the_first_is_reversed(boss, company, books):
    e = yearend.close_year(actor=boss, company=company, start=NOV[0], end=NOV[1], retained_earnings=books["3000"])
    with pytest.raises(Conflict) as x:
        yearend.close_year(actor=boss, company=company, start=NOV[0], end=NOV[1], retained_earnings=books["3000"])
    assert x.value.code == "already_closed"
    reverse_entry(actor=boss, entry=e, reason="Closed too early")
    assert st.balance_sheet(boss, company.pk, as_of=NOV[1])["current_earnings"] == D(600)
    again = yearend.close_year(actor=boss, company=company, start=NOV[0], end=NOV[1], retained_earnings=books["3000"])
    assert again.pk != e.pk


@pytest.mark.parametrize("acct,code", [("1100", "bad_retained_account"), ("4100", "bad_retained_account")])
def test_retained_earnings_must_be_an_equity_account(boss, company, books, acct, code):
    with pytest.raises(ValidationFailure) as x:
        yearend.close_year(actor=boss, company=company, start=NOV[0], end=NOV[1], retained_earnings=books[acct])
    assert x.value.code == code


def test_nothing_to_close_and_bad_ranges_are_refused(boss, company, coa, period):
    with pytest.raises(ValidationFailure) as x:
        yearend.close_year(actor=boss, company=company, start=NOV[0], end=NOV[1], retained_earnings=coa["3000"])
    assert x.value.code == "nothing_to_close"
    with pytest.raises(ValidationFailure):
        yearend.close_year(actor=boss, company=company, start=date(2025, 1, 1), end=date(2026, 11, 30), retained_earnings=coa["3000"])


def test_periods_close_in_order_and_an_open_bank_statement_blocks_the_close(boss, company, coa, period):
    dec = periods.create_period(actor=boss, company=company, name="2026-12", start=date(2026, 12, 1), end=date(2026, 12, 31))
    with pytest.raises(Conflict) as x:
        periods.close_period(actor=boss, period=dec)
    assert x.value.code == "earlier_period_open"
    BankStatement.objects.unscoped().create(company=company, account=coa["1100"], reference="GTB Nov", period_start=date(2026, 11, 1), period_end=NOV[1],
                                            opening_balance=0, closing_balance=0, client_key="k", request_hash="h", created_by=boss)
    with pytest.raises(Conflict) as x:
        periods.close_period(actor=boss, period=period)
    assert x.value.code == "bank_unreconciled" and "GTB Nov" in str(x.value)
    BankStatement.objects.unscoped().update(status="reconciled")
    assert periods.close_checks(period) == []
    assert periods.close_period(actor=boss, period=period).status == "closed"
    assert periods.close_period(actor=boss, period=dec).status == "closed"


def test_statements_need_company_wide_view_permission(make_user, grant, roles, company, books):
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        st.balance_sheet(nobody, company.pk, as_of=NOV[1])
    with pytest.raises(PermissionFailure):
        yearend.close_year(actor=nobody, company=company, start=NOV[0], end=NOV[1], retained_earnings=books["3000"])
