from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.tests.conftest import coa, period  # noqa: F401
from apps.catalog.services import catalogue as cat
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.inventory.services.ledger import Line, post_move
from apps.inventory.tests.conftest import boss, loc_a1, loc_a2, move, unit, v1, v2  # noqa: F401
from apps.manufacturing.services import boms, production, setup

D = Decimal
DAY = date(2026, 11, 15)  # inside the test period


@pytest.fixture
def mfg_accounts(company, boss, coa, period):  # noqa: F811
    # the sample chart has no work-in-progress account: another asset account stands in for it
    return setup.set_accounts(actor=boss, company=company, inventory=coa["1200"], wip=coa["1100"], conversion=coa["5100"])


@pytest.fixture
def finished(company, boss, unit):  # noqa: F811
    return cat.create_product(actor=boss, company=company, name="Finished", unit=unit, sku="FIN").default_variant()


@pytest.fixture
def bom(company, boss, finished, v1, v2):  # noqa: F811
    """One run makes 10 finished units from 20 of v1 and 5 of v2 (v2 allows 10% scrap)."""
    return boms.create_bom(actor=boss, company=company, code="rec1", name="Finished recipe", output_variant_id=finished.pk, output_quantity="10",
                           components=[boms.ComponentIn(v1.pk, "20"), boms.ComponentIn(v2.pk, "5", "10")])


@pytest.fixture
def stocked(boss, company, branch_a, loc_a1, v1, v2):  # noqa: F811
    # 100 of v1 at 5, 50 of v2 at 8 (FIFO: a cheaper layer first, then a dearer one for v1)
    post_move(actor=boss, company=company, branch=branch_a, move_type="receipt", source_type="seed", source_id="s1",
              lines=[Line(v1.pk, D(10), to_location_id=loc_a1.pk, unit_cost=D(4)), Line(v2.pk, D(50), to_location_id=loc_a1.pk, unit_cost=D(8))])
    post_move(actor=boss, company=company, branch=branch_a, move_type="receipt", source_type="seed", source_id="s2",
              lines=[Line(v1.pk, D(90), to_location_id=loc_a1.pk, unit_cost=D(5))])


@pytest.fixture
def order(boss, company, branch_a, bom, loc_a1, loc_a2, mfg_accounts, stocked):  # noqa: F811
    o, _ = production.create_order(actor=boss, company=company, branch=branch_a, bom=bom, planned_quantity="20", source_location=loc_a1, output_location=loc_a2,
                                   client_key="mo1")
    return production.release_order(actor=boss, order=o)
