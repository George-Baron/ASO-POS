# ruff: noqa: F811
"""Reports: sales net of voids and returns, top products, stock value, the dashboard, and who may see what."""

from datetime import UTC, date, datetime

import pytest

from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.reports.selectors import reports
from apps.sales.models import SaleVoid
from apps.sales.services import returns as rt
from apps.sales.tests.conftest import D, L, P
from apps.sales.tests.test_returns import approve, manager, policy, raise_return  # noqa: F401

pytestmark = pytest.mark.django_db
DAY = date(2026, 11, 15)


def day(d=DAY):
    return dict(date_from=d, date_to=d)


@pytest.fixture
def sale(sell, till1, v1, v2):  # noqa: F811
    """net 25 (2 x I1 @10 and 1 x I2 @5), tax 1.5, total 26.5, cost 14 (2 x 6 + 1 x 2). Paid 21.5 cash and 5 card."""
    s, _ = sell(till1, [L(v1, 2, "10", "7.5"), L(v2, 1, "5")], [P("cash", "21.5"), P("card", "5")])
    return s


def test_the_sales_summary_adds_up_a_day_with_cost_and_profit(boss, company, sale):
    r = reports.sales_summary(boss, company.pk, **day())
    assert r["rows"][0]["date"] == DAY
    assert r["totals"] == dict(sales=1, net_sales=D(25), tax=D("1.5"), total=D("26.5"), cost=D(14), returns=D(0), gross_profit=D(11))
    assert {m["method"]: m["amount"] for m in r["by_method"]} == {"cash": D("21.5"), "card": D(5)}


def test_a_day_with_no_sales_is_simply_empty(boss, company, sale):
    r = reports.sales_summary(boss, company.pk, **day(date(2026, 11, 16)))
    assert r["rows"] == [] and r["totals"]["net_sales"] == D(0) and r["by_method"] == []


def test_a_voided_sale_is_left_out(boss, company, branch_a, sale, till1):
    SaleVoid.objects.unscoped().create(company=company, branch=branch_a, sale=sale, reference="V1", client_key="v", reason="x", cashier=boss, authorised_by=boss,
                                       voided_at=datetime(2026, 11, 15, 11, 0, tzinfo=UTC), total=D("26.5"), cash_amount=D("21.5"), bank_amount=D(5), cost_total=D(14))
    assert reports.sales_summary(boss, company.pk, **day())["totals"]["sales"] == 0
    assert reports.top_products(boss, company.pk, **day())["rows"] == []


def test_a_completed_return_comes_off_net_sales_and_cost_on_the_day_it_completed(boss, company, manager, policy, sale, v1):  # noqa: F811
    ret, _ = raise_return(boss, sale, v1, "1")
    approve(ret, boss, manager)
    rt.complete_return(actor=boss, ret=ret)
    ret.refresh_from_db()
    today = ret.completed_at.date()
    r = reports.sales_summary(boss, company.pk, date_from=min(DAY, today), date_to=max(DAY, today))
    assert r["totals"]["returns"] == D(10) and r["totals"]["net_sales"] == D(15) and r["totals"]["cost"] == D(8) and r["totals"]["gross_profit"] == D(7)


def test_top_products_rank_by_net_sales_with_margin(boss, company, sale, v1, v2):
    rows = reports.top_products(boss, company.pk, **day())["rows"]
    assert [r["sku"] for r in rows] == [v1.sku, v2.sku]
    assert (rows[0]["quantity"], rows[0]["net_sales"], rows[0]["gross_profit"]) == (D(2), D(20), D(8))
    assert len(reports.top_products(boss, company.pk, limit=1, **day())["rows"]) == 1


def test_stock_valuation_values_what_is_on_hand_at_cost(boss, company, branch_a, stocked, v1, v2):
    r = reports.stock_valuation(boss, company.pk)
    by = {x["sku"]: x for x in r["rows"]}
    assert (by[v1.sku]["quantity"], by[v1.sku]["value"], by[v1.sku]["average_cost"]) == (D(10), D(60), D(6))
    assert r["total_value"] == D(80) and r["branches"][0]["branch"] == branch_a.pk


def test_stock_value_follows_a_sale(boss, company, sale):
    assert reports.stock_valuation(boss, company.pk)["total_value"] == D(66)  # 80 - cost 14


def test_the_dashboard_shows_sales_stock_and_what_is_owed(boss, company, sale):
    d = reports.dashboard(boss, company.pk)
    assert d["sales"]["month_to_date"] is not None and d["stock_value"] == D(66) and "owed_to_us" in d and "owed_by_us" in d
    assert len(d["sales"]["last_7_days"]) <= 7


def test_a_bad_range_is_refused(boss, company):
    with pytest.raises(ValidationFailure) as e:
        reports.sales_summary(boss, company.pk, date_from=date(2026, 12, 1), date_to=date(2026, 11, 1))
    assert e.value.code == "bad_dates"
    with pytest.raises(ValidationFailure) as e:
        reports.sales_summary(boss, company.pk, date_from=date(2024, 1, 1), date_to=date(2026, 11, 1))
    assert e.value.code == "range_too_long"


def test_without_the_permission_nothing_is_shown(make_user, grant, roles, company, sale):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        reports.sales_summary(u, company.pk, **day())
    with pytest.raises(PermissionFailure):
        reports.stock_valuation(u, company.pk)
    assert "sales" not in reports.dashboard(u, company.pk) and "stock_value" not in reports.dashboard(u, company.pk)


def test_a_branch_user_sees_only_their_branch(make_user, grant, roles, company, branch_b, branch_a, sale):
    u = make_user("b@x.com")
    grant(u, roles["admin"], company, branch_b)
    r = reports.sales_summary(u, company.pk, **day())
    assert r["totals"]["sales"] == 0 and reports.stock_valuation(u, company.pk)["total_value"] == D(0)
