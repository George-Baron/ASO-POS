from decimal import Decimal

import pytest

from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.inventory.tests.conftest import boss, loc_a1, loc_a2, move, receive, unit, v1, v2  # noqa: F401
from apps.quality.services import inspections

D = Decimal


@pytest.fixture
def plan(boss, company, v1):  # noqa: F811
    return inspections.save_plan(actor=boss, company=company, code="rm1", name="Raw material check", variant_id=v1.pk, criteria=[
        {"name": "Packaging intact", "kind": "pass_fail"}, {"name": "Moisture %", "kind": "measure", "max": "12"}])


@pytest.fixture
def stock(move, v1, loc_a1):  # noqa: F811
    receive(move, v1, loc_a1, 50, 4)
