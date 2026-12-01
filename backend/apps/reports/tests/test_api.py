import pytest

from apps.reports.tests.test_reports import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
U = "/api/v1/reports/"


def test_reports_over_the_api(api_as, boss, company, sale):
    a = api_as(boss)
    s = a.get(U + f"sales-summary/?company={company.pk}&date_from=2026-11-15&date_to=2026-11-15").json()
    assert s["totals"]["net_sales"] == "25.0000" and s["rows"][0]["date"] == "2026-11-15"
    t = a.get(U + f"top-products/?company={company.pk}&date_from=2026-11-15&date_to=2026-11-15&limit=5").json()
    assert len(t["rows"]) == 2 and t["rows"][0]["net_sales"] == "20.0000"
    v = a.get(U + f"stock-valuation/?company={company.pk}").json()
    assert v["total_value"] == "66.0000"
    d = a.get(U + f"dashboard/?company={company.pk}").json()
    assert d["stock_value"] == "66.0000" and "sales" in d


def test_bad_parameters_are_400_and_a_viewer_is_403(api_as, make_user, grant, roles, company, boss, sale):
    assert api_as(boss).get(U + f"sales-summary/?company={company.pk}&date_from=nope&date_to=2026-11-15").status_code == 400
    assert api_as(boss).get(U + "stock-valuation/").status_code == 400
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    assert api_as(u).get(U + f"stock-valuation/?company={company.pk}").status_code == 403
