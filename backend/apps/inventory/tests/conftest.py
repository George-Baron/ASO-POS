from decimal import Decimal

import pytest

from apps.catalog.services import catalogue as cat
from apps.core.models import StockLocation
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.inventory.services.ledger import Line, post_move

D = Decimal


@pytest.fixture
def loc_a1(company, branch_a, wh_a):
    return StockLocation.objects.unscoped().create(company=company, branch=branch_a, warehouse=wh_a, code="A1", name="A1")


@pytest.fixture
def loc_a2(company, branch_a, wh_a):
    return StockLocation.objects.unscoped().create(company=company, branch=branch_a, warehouse=wh_a, code="A2", name="A2")


@pytest.fixture
def loc_b1(company, branch_b, wh_b):
    return StockLocation.objects.unscoped().create(company=company, branch=branch_b, warehouse=wh_b, code="B1", name="B1")


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("boss@x.com"), roles["admin"], company).user  # admin role holds "*"


@pytest.fixture
def unit(company, boss):
    return cat.create_unit(actor=boss, company=company, code="pcs", name="Pieces")


@pytest.fixture
def v1(company, boss, unit):
    return cat.create_product(actor=boss, company=company, name="Item 1", unit=unit, sku="I1").default_variant()


@pytest.fixture
def v2(company, boss, unit):
    return cat.create_product(actor=boss, company=company, name="Item 2", unit=unit, sku="I2").default_variant()


@pytest.fixture
def vneg(company, boss, unit):
    return cat.create_product(actor=boss, company=company, name="Neg", unit=unit, sku="NEG",
                              allow_negative_stock=True).default_variant()


@pytest.fixture
def vbatch(company, boss, unit):
    p = cat.create_product(actor=boss, company=company, name="Batchy", unit=unit, sku="BT", track_batches=True)
    return p.default_variant()


_n = {"i": 0}


def src():
    _n["i"] += 1
    return f"T-{_n['i']}"


@pytest.fixture
def move(boss, company, branch_a):
    """post_move shortcut: move(lines, branch=..., type=...)."""
    def _move(lines, *, branch=branch_a, move_type="receipt", source_type="test", source_id=None, actor=boss, **kw):
        return post_move(actor=actor, company=company, branch=branch, move_type=move_type, source_type=source_type,
                         source_id=source_id or src(), lines=lines, **kw)
    return _move


def receive(move, variant, loc, qty, cost, **kw):
    return move([Line(variant_id=variant.pk, quantity=D(qty), to_location_id=loc.pk, unit_cost=D(cost),
                      batch_id=kw.pop("batch_id", None))], move_type="receipt", **kw)


def issue(move, variant, loc, qty, **kw):
    return move([Line(variant_id=variant.pk, quantity=D(qty), from_location_id=loc.pk,
                      batch_id=kw.pop("batch_id", None))], move_type="issue", **kw)
