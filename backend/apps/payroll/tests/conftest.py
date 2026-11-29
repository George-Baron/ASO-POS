from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import Account
from apps.accounting.services import chart, periods
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.payroll.services import employees, rules, runs, setup

D = Decimal
# Every rate in these tests is made up for the test and means nothing: 10% pension, bands 0 / 10% / 20%, and so on.
CSV = """code,name,type,parent_code,postable
1000,Assets,asset,,
1100,Bank,asset,1000,
2000,Liabilities,liability,,
2100,Net pay payable,liability,2000,
2200,Income tax payable,liability,2000,
2300,Pension payable,liability,2000,
2400,Employer fund payable,liability,2000,
5000,Expenses,expense,,
5100,Salaries,expense,5000,
5200,Allowances,expense,5000,
5300,Employer fund cost,expense,5000,
"""


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("hr@x.com"), roles["admin"], company).user


@pytest.fixture
def second(make_user, roles, grant, company):
    return grant(make_user("hr2@x.com"), roles["admin"], company).user


@pytest.fixture
def coa(company, boss):
    chart.import_chart(actor=boss, company=company, csv_text=CSV)
    return {a.code: a for a in Account.objects.unscoped().filter(company=company)}


@pytest.fixture
def period(company, boss):
    return periods.create_period(actor=boss, company=company, name="2026-11", start=date(2026, 11, 1), end=date(2026, 11, 30))


@pytest.fixture
def accounts(company, boss, coa, period):
    return setup.set_accounts(actor=boss, company=company, net_pay_payable_id=coa["2100"].pk, tax_payable_id=coa["2200"].pk)


@pytest.fixture
def rule_set(company, boss, coa):
    """TEST-ONLY numbers. Housing 20% of basic (taxable, pensionable), transport fixed 5,000 (taxable), pension 10% of pensionable
    (reduces taxable pay), employer fund 5% of gross. Yearly bands: 0-120,000 at 10%, 120,000-240,000 at 20%, above at 30%. Relief: fixed 12,000."""
    return rules.create_rule_set(
        actor=boss, company=company, name="TEST-ONLY rules", valid_from=date(2026, 1, 1), valid_to=None, basic_account_id=coa["5100"].pk, annual_fixed_relief="12000",
        source_note="made up for tests",
        components=[
            rules.CompIn("HOUSING", "Housing", "earning", "percent_of_basic", rate="20", taxable=True, pensionable=True, expense_account_id=coa["5200"].pk),
            rules.CompIn("TRANSPORT", "Transport", "earning", "fixed", amount="5000", taxable=True, expense_account_id=coa["5200"].pk),
            rules.CompIn("PENSION", "Pension", "deduction", "percent_of_pensionable", rate="10", reduces_taxable=True, liability_account_id=coa["2300"].pk),
            rules.CompIn("FUND", "Employer fund", "employer", "percent_of_gross", rate="5", expense_account_id=coa["5300"].pk, liability_account_id=coa["2400"].pk),
        ],
        bands=[rules.BandIn("0", "120000", "10"), rules.BandIn("120000", "240000", "20"), rules.BandIn("240000", None, "30")])


@pytest.fixture
def reviewed(boss, second, rule_set):
    return rules.review_rule_set(actor=second, rule_set=rule_set)


@pytest.fixture
def staff(company, branch_a, boss):
    return employees.create_employee(actor=boss, company=company, branch=branch_a, code="e1", full_name="Ada Test", start_date=date(2025, 1, 1), monthly_basic="100000")


@pytest.fixture
def run(company, branch_a, boss, reviewed, staff, accounts):
    r, _ = runs.create_run(actor=boss, company=company, branch=branch_a, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=reviewed, client_key="r1")
    return runs.calculate_run(actor=boss, run=r)
