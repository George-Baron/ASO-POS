"""Step 10 report builder: a report's total is the figure the records show; permissions are the same as everywhere else; schedules land in the library."""
from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import JournalLine
from apps.accounting.tests.conftest import coa, cr, dr, period, post  # noqa: F401
from apps.core.exceptions import PermissionFailure
from apps.core.models import Role
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.documents.services import library
from apps.inventory.models import StockLayer
from apps.inventory.tests.conftest import loc_a1, move, receive, unit, v1, v2  # noqa: F401
from apps.reports.services import builder as b

pytestmark = pytest.mark.django_db
D = Decimal
NOV = (date(2026, 11, 1), date(2026, 11, 30))


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("boss@x.com"), roles["admin"], company).user


@pytest.fixture
def books(post, coa, period):  # noqa: F811
    post([dr(coa["1100"], "700"), cr(coa["4100"], "700")])
    post([dr(coa["1100"], "300"), cr(coa["4100"], "300")], entry_date=date(2026, 11, 20))
    post([dr(coa["5100"], "250"), cr(coa["1100"], "250")], entry_date=date(2026, 11, 21))
    return coa


def test_report_totals_equal_the_ledger_whatever_the_grouping(boss, company, books):
    direct = JournalLine.objects.unscoped().filter(entry__company=company, account__type="income").aggregate(c=__import__("django.db.models", fromlist=["Sum"]).Sum("credit"))["c"]
    for g in ("month", "branch", "account"):
        r = b.run_report(boss, company.pk, "ledger_revenue", g, *NOV)
        assert D(r["total"]) == direct == D("1000"), g
    assert D(b.run_report(boss, company.pk, "ledger_expenses", "month", *NOV)["total"]) == D("250")
    by_month = b.run_report(boss, company.pk, "ledger_revenue", "month", *NOV)
    assert [(x["key"], x["value"]) for x in by_month["rows"]] == [("2026-11", "1000.0000")]


def test_stock_value_equals_the_stock_layers(boss, company, branch_a, loc_a1, move, v1, v2):  # noqa: F811
    receive(move, v1, loc_a1, 50, 4)
    receive(move, v2, loc_a1, 10, 7.5)
    direct = sum((x.remaining * x.unit_cost for x in StockLayer.objects.unscoped().filter(company=company, remaining__gt=0)), D(0))
    assert direct == D("275")
    for g in ("branch", "product"):
        assert D(b.run_report(boss, company.pk, "stock_value", g, *NOV)["total"]) == direct


def test_a_report_needs_the_permission_the_figure_needs(company, books, make_user, grant):
    only_builder = Role.objects.create(name="Builder only", permissions=["reports.builder.manage", "accounting.journal.view"])
    u = make_user("u@x.com")
    grant(u, only_builder, company)
    assert b.run_report(u, company.pk, "ledger_revenue", "month", *NOV)["total"] == "1000.0000"
    with pytest.raises(PermissionFailure):
        b.run_report(u, company.pk, "payroll_net", "month", *NOV)  # a payroll figure is not easier to reach through the builder
    assert [m["key"] for m in b.catalogue(u, company.pk)] == ["ledger_revenue", "ledger_expenses"]
    with pytest.raises(PermissionFailure):
        b.save_definition(actor=u, company=company, name="Payroll", metric="payroll_net", group_by="month", period_kind="this_month")


def test_payroll_report_is_refused_over_the_api_without_the_payroll_permission(api_as, company, make_user, grant):
    r = Role.objects.create(name="Reporter", permissions=["reports.builder.manage", "reports.sales.view"])
    u = make_user("rep@x.com")
    grant(u, r, company)
    q = f"company={company.pk}&metric=payroll_net&group_by=month&date_from=2026-11-01&date_to=2026-11-30"
    assert api_as(u).get(f"/api/v1/reports/builder/run/?{q}").status_code == 403
    assert api_as(u).get(f"/api/v1/reports/payroll-cost/?company={company.pk}&date_from=2026-11-01&date_to=2026-11-30").status_code == 403


def test_exports_hold_the_same_total_and_neutralise_formulas(boss, company, books):
    r = b.run_report(boss, company.pk, "ledger_revenue", "account", *NOV)
    import io

    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(b.to_xlsx(r))).active
    assert ws.cell(row=ws.max_row, column=2).value == 1000.0
    assert b.to_pdf(r)[:5] == b"%PDF-" and b"Total,1000.0000" in b.to_csv(r)
    assert b._safe("=HYPERLINK(1)") == "'=HYPERLINK(1)" and b._safe("-12.5") == "-12.5"


def test_a_saved_definition_reruns_and_a_schedule_saves_to_the_library(boss, company, books):
    d = b.save_definition(actor=boss, company=company, name="Monthly income", metric="ledger_revenue", group_by="month", period_kind="custom", date_from=NOV[0], date_to=NOV[1])
    assert b.run_definition(boss, d)["total"] == "1000.0000"
    s = b.schedule(actor=boss, definition=d, frequency="monthly", first_run=date(2026, 11, 20), file_format="xlsx")
    done = b.run_due_schedules(today=date(2026, 11, 20))
    assert len(done) == 1 and "document" in done[0]
    docs = library.visible_documents(boss, company.pk, category="Scheduled reports")
    assert len(docs) == 1
    s.refresh_from_db()
    assert s.next_run == date(2026, 12, 20) and s.last_document_id == docs[0].pk
    assert b.run_due_schedules(today=date(2026, 11, 21)) == []  # not due again


def test_a_schedule_cannot_show_more_than_its_owner_may_see(boss, company, books, make_user, grant):
    low = Role.objects.create(name="Low", permissions=["reports.builder.manage", "accounting.journal.view", "documents.library.upload", "documents.library.view"])
    u = make_user("low@x.com")
    grant(u, low, company)
    d = b.save_definition(actor=u, company=company, name="Mine", metric="ledger_revenue", group_by="month", period_kind="this_month")
    b.schedule(actor=u, definition=d, frequency="daily", first_run=date(2026, 11, 14))
    low.permissions = ["reports.builder.manage"]  # the owner loses the permission after scheduling
    low.save()
    from apps.core.services import rbac
    rbac.invalidate(u)
    out = b.run_due_schedules(today=date(2026, 11, 20))
    assert "error" in out[0]
