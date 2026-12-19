"""After a carton sale: returns and voids put back base units (never the pack count) at the cost that left."""

import pytest

from apps.catalog.services import packaging as pk
from apps.inventory.models import StockQuant
from apps.sales.models import SaleLine
from apps.sales.services import returns as rt
from apps.sales.services import sales as sale_svc
from apps.sales.tests.conftest import D, P, accounts, sell, stocked, till1  # noqa: F401
from apps.sales.tests.test_returns import approve, manager, policy  # noqa: F401
from apps.sales.tests.test_sync import SALES, client, token  # noqa: F401
from apps.sales.tests.test_voids import VOID, body, open_shift  # noqa: F401

pytestmark = pytest.mark.django_db


def on_hand(v):
    return sum((q.quantity for q in StockQuant.objects.unscoped().filter(variant_id=v.pk)), D(0))


@pytest.fixture
def carton(boss, v1):
    return pk.create_packaging(actor=boss, variant=v1, name="Carton", code="CTN", factor=5)


def carton_line(v, packs, carton, price="30"):
    return sale_svc.SaleLineIn(v.pk, D(packs), D(price), D(0), D(0), carton.pk, D(5))


def test_returning_part_of_a_carton_sale_puts_back_the_right_number_of_pieces_at_the_right_cost(boss, manager, policy, sell, till1, v1, carton):  # noqa: F811
    s, _ = sell(till1, [carton_line(v1, 2, carton)], [P("cash", "60")])  # 2 cartons of 5 = 10 pieces, cost 6 each
    assert on_hand(v1) == 0
    ln = SaleLine.objects.unscoped().get(sale=s)
    ret, _ = rt.create_return(actor=boss, sale=s, client_key="r1", reason="Damaged", refund_method="cash",
                              lines=[rt.ReturnLineIn(ln.pk, D(1))])  # one carton back
    approve(ret, boss, manager)
    done, _ = rt.complete_return(actor=boss, ret=ret)
    assert on_hand(v1) == 5  # five pieces, not one
    assert done.cost_total == D(30)  # 5 pieces x 6
    assert done.total_value == D(30)


def test_voiding_a_carton_sale_puts_every_piece_back(token, boss, v1, stocked, open_shift, till1, carton):  # noqa: F811
    from apps.sales.tests.test_sync import BOSS
    BOSS["u"] = boss
    sale = {"client_txn_id": "o-9", "sold_at": "2026-11-15T10:00:00Z", "cashier": boss.pk,
            "lines": [{"variant": v1.pk, "quantity": "2", "unit_price": "30", "packaging": carton.pk, "factor": "5"}],
            "payments": [{"method": "cash", "amount": "60"}]}
    assert client(token).post(SALES, {"sales": [sale]}, format="json").json()["results"][0]["status"] == "created"
    assert on_hand(v1) == 0
    r = client(token).post(VOID, body(txn="o-9"), format="json")
    assert r.status_code == 200, r.content
    assert on_hand(v1) == 10
