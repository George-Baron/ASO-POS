# ruff: noqa: F811
"""VAT: off until a company switches it on; then the server sets each line's rate from the product's VAT class."""

import pytest

from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.sales.models import SaleLine
from apps.sales.services import setup
from apps.sales.tests.conftest import D, L, P, accounts, sell, stocked, till1, till2  # noqa: F401
from apps.sales.tests.test_sync import client, token  # noqa: F401

pytestmark = pytest.mark.django_db


def classify(v, cls):
    v.product.vat_class = cls
    v.product.save()


def test_vat_is_off_by_default_and_a_till_rate_is_left_as_it_always_was(sell, till1, v1, company):
    s, _ = sell(till1, [L(v1, 1, "100", "7.5")], [P("cash", "107.5")])
    assert s.tax_total == D("7.5")  # off: no change from earlier behaviour


def test_when_on_standard_products_are_charged_the_company_rate_and_the_till_cannot_change_it(sell, till1, v1, boss, company):
    setup.set_vat(actor=boss, company=company, enabled=True, rate="7.5")
    s, _ = sell(till1, [L(v1, 2, "100", "0")], [P("cash", "215")])  # the till said 0%; the office says 7.5%
    assert (s.subtotal, s.tax_total, s.total) == (D(200), D(15), D(215))
    assert SaleLine.objects.unscoped().get(sale=s).tax_rate == D("7.5")


def test_zero_rated_and_exempt_products_carry_no_tax_and_a_mixed_sale_adds_up(sell, till1, v1, v2, boss, company):
    setup.set_vat(actor=boss, company=company, enabled=True, rate="7.5")
    classify(v2, "zero")
    s, _ = sell(till1, [L(v1, 1, "100", "99"), L(v2, 1, "40", "7.5")], [P("cash", "147.5")])
    assert (s.subtotal, s.tax_total, s.total) == (D(140), D("7.5"), D("147.5"))
    classify(v2, "exempt")
    s2, _ = sell(till1, [L(v2, 1, "40", "7.5")], [P("cash", "40")], txn="tx-2")
    assert s2.tax_total == D(0)


def test_the_company_rate_is_its_own_to_set_and_is_checked(boss, company, make_user):
    for bad in ("-1", "101", "abc", "7.55555"):
        with pytest.raises(ValidationFailure):
            setup.set_vat(actor=boss, company=company, enabled=True, rate=bad)
    with pytest.raises(PermissionFailure):
        setup.set_vat(actor=make_user("nobody@example.com"), company=company, enabled=True, rate="7.5")
    row = setup.set_vat(actor=boss, company=company, enabled=False, rate="5")
    assert (row.vat_enabled, row.vat_rate) == (False, D("5"))


def test_the_till_downloads_the_rule_and_each_products_class(boss, company, v1, token, till1, accounts):  # noqa: F811
    setup.set_vat(actor=boss, company=company, enabled=True, rate="7.5")
    classify(v1, "exempt")
    c = client(token)
    assert c.get("/api/v1/devices/sync/cashiers/").json()["vat"] == {"enabled": True, "rate": "7.5000"}
    rows = c.get("/api/v1/devices/sync/catalog/").json()["results"]
    assert {r["id"]: r["vat_class"] for r in rows}[v1.pk] == "exempt"
