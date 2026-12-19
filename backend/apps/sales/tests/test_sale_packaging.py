"""Selling by pack (doc 28): price per pack, stock leaves in base units, snapshot on the line, offline carton sync and conflict."""

from datetime import date
from decimal import Decimal

import pytest

from apps.catalog.services import packaging as pk
from apps.core.exceptions import Conflict, ValidationFailure
from apps.inventory.models import StockQuant
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy  # noqa: F401
from apps.sales.models import RejectedSale, SaleLine
from apps.sales.services import sales as sale_svc
from apps.sales.tests.conftest import P
from apps.sales.tests.test_sync import CATALOG, SALES, client, token  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def carton(boss, v1):
    return pk.create_packaging(actor=boss, variant=v1, name="Carton", code="CTN", factor=12)


@pytest.fixture(autouse=True)
def plenty(stocked, boss, till1, branch_a, loc_a1, v1):
    from apps.inventory.services.ledger import Line, post_move
    post_move(actor=boss, company=till1.company, branch=branch_a, move_type="receipt", source_type="seed", source_id="plenty",
              lines=[Line(variant_id=v1.pk, quantity=D(200), to_location_id=loc_a1.pk, unit_cost=D(6))])


@pytest.fixture
def priced(boss, manager, company, levels, policy, v1, carton):  # noqa: F811
    return live(boss, manager, company, levels["retail"],
                [ItemIn(v1.pk, "fixed", D(10)), ItemIn(v1.pk, "fixed", D(100), packaging_id=carton.pk)], start=date(2026, 11, 1))


def on_hand(v):
    return sum(q.quantity for q in StockQuant.objects.unscoped().filter(variant=v))


def PL(v, qty, packaging=None, factor=None, price=None):
    return sale_svc.SaleLineIn(v.pk, D(qty), None if price is None else D(price), D(0), D(0), packaging, factor)


def test_a_carton_sells_at_the_carton_price_and_stock_leaves_in_pieces(sell, till1, v1, carton, priced, stocked, boss):
    before = on_hand(v1)
    s, _ = sell(till1, [PL(v1, 2, carton.pk)], [P("cash", "200")])
    ln = SaleLine.objects.unscoped().get(sale=s)
    assert (ln.quantity, ln.unit_price, ln.net_amount) == (D(2), D(100), D(200))
    assert (ln.packaging_id, ln.packaging_name, ln.factor, ln.base_quantity) == (carton.pk, "Carton", D(12), D(24))
    assert on_hand(v1) == before - 24
    assert ln.cost_amount == D(144)  # 24 pieces at cost 6


def test_pieces_and_cartons_on_one_receipt_and_the_piece_line_keeps_the_unit_name(sell, till1, v1, carton, priced, stocked):
    s, _ = sell(till1, [PL(v1, 3), PL(v1, 1, carton.pk)], [P("cash", "130")])
    a, b = SaleLine.objects.unscoped().filter(sale=s).order_by("line_no")
    assert (a.packaging_id, a.factor, a.base_quantity, a.packaging_name) == (None, D(1), D(3), a.packaging_name)
    assert a.packaging_name  # the base unit's name, never blank
    assert (b.factor, b.base_quantity) == (D(12), D(12))


def test_editing_the_pack_size_or_price_later_never_changes_a_recorded_line(sell, till1, v1, carton, priced, stocked, boss):
    s, _ = sell(till1, [PL(v1, 1, carton.pk)], [P("cash", "100")])
    pk.update_packaging(actor=boss, packaging=carton, factor=24, reason="supplier changed the carton")
    ln = SaleLine.objects.unscoped().get(sale=s)
    assert (ln.factor, ln.base_quantity, ln.unit_price) == (D(12), D(12), D(100))


def test_the_till_that_saw_an_old_pack_size_is_refused_not_silently_repriced(sell, till1, v1, carton, priced, stocked, boss):
    pk.update_packaging(actor=boss, packaging=carton, factor=24, reason="changed")
    with pytest.raises(Conflict) as e:
        sell(till1, [PL(v1, 1, carton.pk, factor=12)], [P("cash", "100")])
    assert e.value.code == "packaging_factor_changed"


def test_a_pack_not_allowed_for_sale_or_not_of_this_product_is_refused(sell, till1, v1, v2, carton, priced, stocked, boss):
    other = pk.create_packaging(actor=boss, variant=v2, name="Box", code="BX", factor=5)
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [PL(v1, 1, other.pk, price=10)], [P("cash", "10")])
    assert e.value.code == "unknown_packaging"
    buy_only = pk.create_packaging(actor=boss, variant=v1, name="Pallet", code="PAL", factor=500, sales_allowed=False)
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [PL(v1, 1, buy_only.pk, price=10)], [P("cash", "10")], txn="tx-2")
    assert e.value.code == "packaging_not_for_sale"


def test_fractional_quantities_follow_the_unit_in_base_units(sell, till1, v1, carton, priced, stocked, boss):
    from apps.catalog.services.catalogue import update_unit
    update_unit(actor=boss, unit=v1.product.unit, allows_fraction=False)
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [PL(v1, "0.5")], [P("cash", "5")])  # half a piece
    assert e.value.code == "fractional_base_quantity"
    s, _ = sell(till1, [PL(v1, "0.5", carton.pk)], [P("cash", "60")], txn="tx-2")  # half a carton: no tier that small, so 6 pieces x 10 from the piece price
    assert SaleLine.objects.unscoped().get(sale=s).base_quantity == D(6)


def test_a_replayed_carton_sale_is_not_recorded_twice_and_a_changed_one_is_a_mismatch(sell, till1, v1, carton, priced, stocked):
    s1, c1 = sell(till1, [PL(v1, 1, carton.pk)], [P("cash", "100")])
    s2, c2 = sell(till1, [PL(v1, 1, carton.pk)], [P("cash", "100")])
    assert (c1, c2, s1.pk == s2.pk) == (True, False, True)
    with pytest.raises(Conflict) as e:
        sell(till1, [PL(v1, 1)], [P("cash", "10")])
    assert e.value.code == "idempotency_mismatch"


def test_offline_carton_sale_syncs_and_a_pack_size_conflict_becomes_a_refused_sale_for_review(token, boss, v1, carton, priced, stocked):
    ok = {"client_txn_id": "c-1", "sold_at": "2026-11-15T10:00:00Z", "cashier": boss.pk,
          "lines": [{"variant": v1.pk, "quantity": "1", "packaging": carton.pk, "factor": "12"}],
          "payments": [{"method": "cash", "amount": "100"}]}
    r = client(token).post(SALES, {"sales": [ok]}, format="json").json()["results"]
    assert r[0]["status"] == "created"
    assert client(token).post(SALES, {"sales": [ok]}, format="json").json()["results"][0]["status"] == "duplicate"
    pk.update_packaging(actor=boss, packaging=carton, factor=24, reason="changed while till was offline")
    late = {**ok, "client_txn_id": "c-2"}
    r = client(token).post(SALES, {"sales": [late]}, format="json").json()["results"][0]
    assert r["status"] == "rejected" and r["code"] == "packaging_factor_changed"
    assert RejectedSale.objects.unscoped().filter(client_txn_id="c-2", code="packaging_factor_changed").exists()
    assert SaleLine.objects.unscoped().filter(sale__client_txn_id="c-2").count() == 0


def test_the_migration_backfill_gives_old_lines_factor_one_and_the_unit_name(sell, till1, v1, stocked):
    """Runs the 0018 backfill function over a real sale whose new columns were blanked, as an old row would be."""
    import importlib

    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    s, _ = sell(till1, [PL(v1, 3, price=10)], [P("cash", "30")], txn="old-1")
    with connection.cursor() as cur:  # (settle deferred FK checks first, or Postgres refuses to alter the table)
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    with connection.cursor() as cur:  # blank the new columns the way an old row has them (the trigger normally forbids this)
        cur.execute("ALTER TABLE sales_saleline DISABLE TRIGGER sales_saleline_append_only")
        cur.execute("UPDATE sales_saleline SET base_quantity = 0, packaging_name = '' WHERE sale_id = %s", [s.pk])
        cur.execute("ALTER TABLE sales_saleline ENABLE TRIGGER sales_saleline_append_only")
    historical = MigrationExecutor(connection).loader.project_state([("sales", "0018_sale_line_packaging")]).apps  # as a migration sees models
    importlib.import_module("apps.sales.migrations.0018_sale_line_packaging").backfill(historical, None)
    ln = SaleLine.objects.unscoped().get(sale=s)
    assert (ln.base_quantity, ln.factor, ln.packaging_id, ln.packaging_name) == (D(3), D(1), None, v1.product.unit.name)
    with pytest.raises(Exception, match="append-only"):  # the trigger is back on afterwards
        with connection.cursor() as cur:
            cur.execute("UPDATE sales_saleline SET factor = 2 WHERE sale_id = %s", [s.pk])


def test_the_till_catalogue_carries_packs_with_their_own_prices(token, boss, v1, carton, priced, stocked):
    c = client(token)
    rows = c.get(CATALOG).json()["results"]
    row = next(r for r in rows if r["id"] == v1.pk)
    assert row["price"] == "10.0000" and row["allows_fraction"] is True
    assert [(p["name"], p["factor"], p["price"]) for p in row["packs"]] == [("Carton", "12.0000", "100.0000")]
