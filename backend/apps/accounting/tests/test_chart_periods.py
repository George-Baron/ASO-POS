"""Chart of accounts import and fiscal periods."""

from datetime import date

import pytest

from apps.accounting.models import Account, FiscalPeriod
from apps.accounting.services import chart, periods
from apps.accounting.tests.conftest import CHART_CSV, cr, dr
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent

pytestmark = pytest.mark.django_db


# --- chart import ---------------------------------------------------------------------------------------------
def test_import_builds_the_tree_with_groups_not_postable(company, boss):
    summary = chart.import_chart(actor=boss, company=company, csv_text=CHART_CSV)
    assert summary == {"created": 10, "updated": 0, "unchanged": 0}
    by = {a.code: a for a in Account.objects.unscoped().filter(company=company)}
    assert by["1100"].parent_id == by["1000"].pk and by["1100"].is_postable and by["1100"].type == "asset"
    assert not by["1000"].is_postable and not by["4000"].is_postable
    assert AuditEvent.objects.unscoped().filter(action="accounting.chart.imported").count() == 1


def test_reimport_is_idempotent_and_picks_up_renames(company, boss):
    chart.import_chart(actor=boss, company=company, csv_text=CHART_CSV)
    assert chart.import_chart(actor=boss, company=company, csv_text=CHART_CSV) == {"created": 0, "updated": 0, "unchanged": 10}
    renamed = CHART_CSV.replace("Cash,asset", "Cash and bank,asset")
    assert chart.import_chart(actor=boss, company=company, csv_text=renamed)["updated"] == 1
    assert Account.objects.unscoped().get(company=company, code="1100").name == "Cash and bank"


@pytest.mark.parametrize("csv_text,code", [
    ("code,name,type,parent_code\n1000,A,asset,\n1000,B,asset,\n", "duplicate_code"),
    ("code,name,type,parent_code\n1000,A,asset,\n1001,B,wizard,\n", "bad_account_type"),
    ("code,name,type,parent_code\n1000,A,asset,\n1001,B,asset,9999\n", "unknown_parent"),
    ("code,name,type,parent_code\n1000,A,asset,1001\n1001,B,asset,1000\n", "chart_cycle"),
    ("code,name,type,parent_code\n ,A,asset,\n", "code_required"),
    ("code,name,type,parent_code\n1000,,asset,\n", "name_required"),
    ("code,name,type,parent_code\n1000,A,asset,\n1001,B,liability,1000\n", "parent_type_mismatch"),
    ("name,type\nA,asset\n", "bad_header"),
    ("", "bad_header"),
])
def test_a_bad_file_is_refused_whole_and_creates_nothing(company, boss, csv_text, code):
    with pytest.raises(ValidationFailure) as exc:
        chart.import_chart(actor=boss, company=company, csv_text=csv_text)
    assert exc.value.code == code
    assert Account.objects.unscoped().count() == 0


def test_codes_are_unique_per_company_ignoring_case(company, other_company, boss, make_user):
    chart.create_account(actor=boss, company=company, code="x1", name="X", type="asset")
    with pytest.raises(Conflict) as exc:
        chart.create_account(actor=boss, company=company, code="X1", name="Y", type="asset")
    assert exc.value.code == "duplicate_code"
    root = make_user("root@x.com", is_superuser=True)
    assert chart.create_account(actor=root, company=other_company, code="x1", name="X", type="asset").pk


def test_account_type_cannot_change_once_the_account_has_postings(company, boss, coa, post, period):
    post([dr(coa["1100"], 10), cr(coa["4100"], 10)])
    with pytest.raises(Conflict) as exc:
        chart.update_account(actor=boss, account=coa["1100"], type="liability")
    assert exc.value.code == "account_in_use"
    chart.update_account(actor=boss, account=coa["1100"], name="Cash on hand")  # renaming is fine


def test_chart_management_needs_the_permission(company, make_user, roles, grant):
    reader = grant(make_user("r@x.com"), roles["catalog_viewer"], company).user
    with pytest.raises(PermissionFailure):
        chart.import_chart(actor=reader, company=company, csv_text=CHART_CSV)


# --- periods ---------------------------------------------------------------------------------------------------
def test_periods_cannot_overlap_or_run_backwards(company, boss, period):
    with pytest.raises(Conflict) as exc:
        periods.create_period(actor=boss, company=company, name="x", start=date(2026, 11, 30), end=date(2026, 12, 15))
    assert exc.value.code == "period_overlap"
    with pytest.raises(ValidationFailure):
        periods.create_period(actor=boss, company=company, name="y", start=date(2026, 12, 31), end=date(2026, 12, 1))
    assert periods.create_period(actor=boss, company=company, name="2026-12", start=date(2026, 12, 1), end=date(2026, 12, 31)).pk


def test_generating_a_fiscal_year_honours_the_start_month(company, boss):
    company.fiscal_year_start_month = 4
    company.save()
    made = periods.generate_fiscal_year(actor=boss, company=company, year=2026)
    assert len(made) == 12
    assert (made[0].start_date, made[-1].end_date) == (date(2026, 4, 1), date(2027, 3, 31))
    assert all(a.end_date.toordinal() + 1 == b.start_date.toordinal() for a, b in zip(made, made[1:], strict=False))
    with pytest.raises(Conflict):
        periods.generate_fiscal_year(actor=boss, company=company, year=2026)


def test_closing_and_reopening_are_audited_and_reopening_needs_a_reason(company, boss, period, reopen_ok):
    periods.close_period(actor=boss, period=period)
    period.refresh_from_db()
    assert period.status == "closed"
    with pytest.raises(ValidationFailure):
        periods.reopen_period(actor=boss, period=period, reason=" ")
    reopen_ok(period, "late supplier invoice")
    periods.reopen_period(actor=boss, period=period, reason="late supplier invoice")
    assert FiscalPeriod.objects.unscoped().get(pk=period.pk).status == "open"
    acts = list(AuditEvent.objects.unscoped().filter(object_id=str(period.pk)).values_list("action", flat=True))
    assert "accounting.period.closed" in acts and "accounting.period.reopened" in acts
