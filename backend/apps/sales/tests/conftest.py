from datetime import UTC, datetime
from decimal import Decimal

import pytest

from apps.accounting.tests.conftest import CHART_CSV, coa, period  # noqa: F401
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.inventory.tests.conftest import boss, loc_a1, loc_b1, receive, unit, v1, v2, vneg  # noqa: F401
from apps.sales.services import sales as sale_svc
from apps.sales.services import setup

D = Decimal
SOLD_AT = datetime(2026, 11, 15, 10, 0, tzinfo=UTC)


@pytest.fixture
def accounts(company, boss, coa):  # noqa: F811
    return setup.set_posting_accounts(actor=boss, company=company, cash=coa["1100"], bank=coa["1100"], revenue=coa["4100"],
                                      vat_payable=coa["2100"], cogs=coa["5100"], inventory=coa["1200"])


@pytest.fixture
def till1(company, branch_a, loc_a1, boss):  # noqa: F811
    return setup.create_terminal(actor=boss, company=company, branch=branch_a, stock_location=loc_a1, code="T01", name="Till 1")


@pytest.fixture
def till2(company, branch_a, loc_a1, boss):  # noqa: F811
    return setup.create_terminal(actor=boss, company=company, branch=branch_a, stock_location=loc_a1, code="T02", name="Till 2")


@pytest.fixture
def stocked(boss, company, branch_a, loc_a1, v1, v2):  # noqa: F811
    """10 x I1 at cost 6, 10 x I2 at cost 2."""
    from apps.inventory.services.ledger import Line, post_move
    post_move(actor=boss, company=company, branch=branch_a, move_type="receipt", source_type="seed", source_id="s1",
              lines=[Line(variant_id=v1.pk, quantity=D(10), to_location_id=loc_a1.pk, unit_cost=D(6)),
                     Line(variant_id=v2.pk, quantity=D(10), to_location_id=loc_a1.pk, unit_cost=D(2))])


def L(v, qty, price, tax="0"):
    return sale_svc.SaleLineIn(v.pk, D(qty), D(price), D(tax))


def P(method, amount, ref=""):
    return sale_svc.PaymentIn(method, D(amount), ref)


@pytest.fixture
def sell(boss, period, accounts, stocked):  # noqa: F811
    def _sell(terminal, lines, payments, txn="tx-1", actor=boss, sold_at=SOLD_AT):
        return sale_svc.record_sale(actor=actor, terminal=terminal, client_txn_id=txn, sold_at=sold_at, lines=lines,
                                    payments=payments)
    return _sell
