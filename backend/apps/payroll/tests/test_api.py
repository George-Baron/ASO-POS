"""Payroll API."""

import pytest

from apps.payroll.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
U = "/api/v1/payroll/"


def test_employees_over_the_api(api_as, boss, company, branch_a):
    a = api_as(boss)
    body = {"company": company.pk, "branch": branch_a.pk, "code": "ap1", "full_name": "Api Person", "start_date": "2026-01-01", "monthly_basic": "50000", "component_amounts": {"transport": "3000"}}
    r = a.post(U + "employees/", body, format="json")
    assert r.status_code == 201 and r.json()["code"] == "AP1" and r.json()["component_amounts"] == {"TRANSPORT": "3000.0000"}
    assert a.post(U + "employees/", body, format="json").status_code == 409
    up = a.patch(U + f"employees/{r.json()['id']}/", {"monthly_basic": "60000", "is_active": False}, format="json")
    assert up.status_code == 200 and up.json()["monthly_basic"] == "60000.0000" and up.json()["is_active"] is False


def test_rule_sets_are_reviewed_by_someone_else_over_the_api(api_as, boss, second, company, coa):
    body = {"company": company.pk, "name": "API rules", "valid_from": "2026-01-01", "basic_account": coa["5100"].pk, "source_note": "from the accountant, test numbers",
            "components": [{"code": "p", "name": "Pension", "kind": "deduction", "calc": "percent_of_basic", "rate": "8", "liability_account": coa["2300"].pk}],
            "bands": [{"lower": "0", "upper": "100000", "rate": "5"}, {"lower": "100000", "rate": "10"}]}
    r = api_as(boss).post(U + "rule-sets/", body, format="json")
    assert r.status_code == 201 and len(r.json()["components"]) == 1 and len(r.json()["bands"]) == 2 and r.json()["status"] == "draft"
    rid = r.json()["id"]
    assert api_as(boss).post(U + f"rule-sets/{rid}/review/").status_code == 409
    ok = api_as(second).post(U + f"rule-sets/{rid}/review/")
    assert ok.status_code == 200 and ok.json()["status"] == "reviewed" and ok.json()["reviewed_by_name"]
    assert api_as(boss).put(U + f"rule-sets/{rid}/", body, format="json").status_code == 409
    cp = api_as(boss).post(U + f"rule-sets/{rid}/copy/", {"name": "API rules v2", "valid_from": "2027-01-01"}, format="json")
    assert cp.status_code == 201 and cp.json()["status"] == "draft"


def test_a_pay_run_goes_through_every_step_over_the_api(api_as, boss, second, company, branch_a, reviewed, staff, accounts, coa):
    a, b = api_as(boss), api_as(second)
    body = {"company": company.pk, "branch": branch_a.pk, "rule_set": reviewed.pk, "period_start": "2026-11-01", "period_end": "2026-11-30", "client_key": "api-run"}
    first, again = a.post(U + "runs/", body, format="json"), a.post(U + "runs/", body, format="json")
    assert (first.status_code, again.status_code) == (201, 200)
    rid = first.json()["id"]
    calc = a.post(U + f"runs/{rid}/calculate/").json()
    assert calc["status"] == "calculated" and calc["total_net"] == "82400.0000" and calc["payslips"][0]["employee_code"] == "E1"
    assert {ln["kind"] for ln in calc["payslips"][0]["lines"]} == {"earning", "deduction", "tax", "employer"}
    assert a.post(U + f"runs/{rid}/approve/").json()["code"] == "same_person"
    assert b.post(U + f"runs/{rid}/approve/").json()["status"] == "approved"
    assert a.post(U + f"runs/{rid}/post/").json()["status"] == "posted"
    assert a.post(U + f"runs/{rid}/pay/", {"from_account": coa["1100"].pk}, format="json").json()["status"] == "paid"
    rev = a.post(U + f"runs/{rid}/reverse/", {"reason": "test"}, format="json")
    assert rev.status_code == 200 and rev.json()["status"] == "reversed"


def test_payroll_accounts_over_the_api(api_as, boss, company, coa, period):
    a = api_as(boss)
    r = a.put(U + "accounts/", {"company": company.pk, "net_pay_payable": coa["2100"].pk, "tax_payable": coa["2200"].pk}, format="json")
    assert r.status_code == 200 and a.get(U + f"accounts/?company={company.pk}").json()["tax_payable"] == coa["2200"].pk


def test_a_viewer_sees_no_pay_data(api_as, make_user, grant, roles, company, staff, run):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    a = api_as(u)
    assert a.get(U + "employees/").status_code == 403 and a.get(U + "runs/").status_code == 403 and a.get(U + "rule-sets/").status_code == 403
