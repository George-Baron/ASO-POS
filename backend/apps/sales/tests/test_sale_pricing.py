"""Server-side pricing in the sale: the till may omit the price (server resolves as of sold_at) or send one (checked, flagged if it differs)."""

from datetime import date
from decimal import Decimal

import pytest

from apps.core.exceptions import ValidationFailure

# Pricing is reached only through its lookup; its test helpers (which sit inside inventory) build the live lists.
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy, pr  # noqa: F401
from apps.sales.models import Sale, SaleLine
from apps.sales.services import sales as sale_svc
from apps.sales.tests.conftest import P  # sales are made on 2026-11-15

pytestmark = pytest.mark.django_db
D = Decimal
EARLY, LATE = date(2026, 11, 10), date(2026, 11, 20)


def NP(v, qty, tax="0"):
    """A till line with no price: the server decides."""
    return sale_svc.SaleLineIn(v.pk, D(qty), None, D(tax))


def L(v, qty, price, tax="0"):
    return sale_svc.SaleLineIn(v.pk, D(qty), D(price), D(tax))


def line_of(sale):
    return SaleLine.objects.unscoped().get(sale=sale)


@pytest.fixture
def retail(boss, manager, company, levels, policy, v1):  # noqa: F811
    return live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(10)), ItemIn(v1.pk, "fixed", D(8), D(5))],
                start=EARLY)


def test_a_line_without_a_price_is_priced_by_the_server(sell, till1, v1, retail):
    sale, _ = sell(till1, [NP(v1, 2)], [P("cash", "20")])
    ln = line_of(sale)
    assert (ln.unit_price, ln.list_price, ln.price_source, ln.price_differs) == (D(10), D(10), "list", False)
    assert ln.price_list_id == retail.pk and sale.total == D(20)


def test_quantity_tiers_are_applied(sell, till1, v1, retail):
    sale, _ = sell(till1, [NP(v1, 5)], [P("cash", "40")])
    assert line_of(sale).unit_price == D(8)


def test_prices_are_resolved_as_of_the_sale_date_not_today(sell, till1, v1, boss, manager, company, levels, policy):  # noqa: F811
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(99))], start=LATE)  # starts after the sale
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [NP(v1, 1)], [P("cash", "99")])
    assert e.value.code == "no_price"
    assert Sale.objects.unscoped().count() == 0


def test_no_price_anywhere_refuses_the_sale_and_writes_nothing(sell, till1, v1):
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [NP(v1, 1)], [P("cash", "1")])
    assert e.value.code == "no_price" and "line 1" in str(e.value).lower()
    assert Sale.objects.unscoped().count() == 0


def test_a_till_price_that_matches_the_list_is_recorded_as_list(sell, till1, v1, retail):
    ln = line_of(sell(till1, [L(v1, 1, "10")], [P("cash", "10")])[0])
    assert (ln.price_source, ln.price_differs, ln.list_price) == ("list", False, D(10))


def test_a_till_price_that_differs_is_kept_but_flagged_so_offline_sales_are_never_lost(sell, till1, v1, retail):
    sale, _ = sell(till1, [L(v1, 1, "7")], [P("cash", "7")])
    ln = line_of(sale)
    assert (ln.unit_price, ln.list_price, ln.price_source, ln.price_differs) == (D(7), D(10), "till", True)
    assert sale.total == D(7)


def test_a_till_price_with_no_list_is_accepted_and_marked_till(sell, till1, v1):
    ln = line_of(sell(till1, [L(v1, 1, "12")], [P("cash", "12")])[0])
    assert (ln.price_source, ln.list_price, ln.price_differs, ln.price_list_id) == ("till", None, False, None)


def test_replaying_a_server_priced_sale_returns_the_original_even_if_prices_change(sell, till1, v1, retail, boss):
    first, created = sell(till1, [NP(v1, 1)], [P("cash", "10")])
    pr.deactivate_price_list(actor=boss, price_list=retail, reason="end of promo")
    again, created2 = sell(till1, [NP(v1, 1)], [P("cash", "10")])
    assert created and not created2 and again.pk == first.pk


def test_negative_till_price_is_still_refused(sell, till1, v1, retail):
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [L(v1, 1, "-1")], [P("cash", "1")])
    assert e.value.code == "bad_price"


def test_http_line_may_omit_the_price(sell, till1, v1, retail, boss):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    r = c.post("/api/v1/sales/sales/", {"terminal": till1.pk, "client_txn_id": "p-1", "sold_at": "2026-11-15T10:00:00Z",
                                        "lines": [{"variant": v1.pk, "quantity": "1"}], "payments": [{"method": "cash", "amount": "10"}]},
               format="json")
    assert r.status_code == 201, r.content
    ln = r.json()["lines"][0]
    assert ln["unit_price"] == "10.0000" and ln["price_source"] == "list" and ln["price_differs"] is False
