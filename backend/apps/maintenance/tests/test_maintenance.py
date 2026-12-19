"""Step 9 maintenance: work orders and preventive schedules on the asset register shared with Finance."""
from datetime import date

import pytest

from apps.accounting.services import assets
from apps.accounting.tests.conftest import coa, period  # noqa: F401
from apps.core.exceptions import Conflict, PermissionFailure
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.maintenance.services import work

pytestmark = pytest.mark.django_db


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("boss@x.com"), roles["admin"], company).user


@pytest.fixture
def asset(boss, company, coa, period):  # noqa: F811
    return assets.create_asset(actor=boss, company=company, branch=None, code="GEN1", name="Generator", cost="120000", salvage_value="0", life_months=60,
                               in_service_date=date(2026, 1, 1), asset_account_id=coa["1200"].pk, accumulated_account_id=coa["1100"].pk, expense_account_id=coa["5100"].pk)


def test_a_work_order_runs_open_to_done_with_costs(boss, company, asset):
    w = work.create_order(actor=boss, company=company, asset_id=asset.pk, description="Replace belt")
    assert w.status == "open" and w.reference
    work.start(actor=boss, order=w, assigned_to="Chidi")
    d = work.complete(actor=boss, order=w, outcome="Belt replaced", labour_cost="5000", parts_cost="12000.50", downtime_hours="2.5")
    assert d.status == "done" and d.parts_cost == __import__("decimal").Decimal("12000.50")
    with pytest.raises(Conflict):
        work.cancel(actor=boss, order=w, reason="oops")


def test_preventive_schedule_makes_one_order_at_a_time_and_moves_on_when_done(boss, company, asset):
    s = work.create_schedule(actor=boss, company=company, asset_id=asset.pk, name="Oil change", interval_days=90, first_due=date(2026, 11, 1))
    first = work.generate_due(actor=boss, company=company, today=date(2026, 11, 20))
    assert len(first) == 1 and first[0].kind == "preventive"
    assert work.generate_due(actor=boss, company=company, today=date(2026, 11, 21)) == []  # still open: no second order
    work.complete(actor=boss, order=first[0], on=date(2026, 11, 22))
    s.refresh_from_db()
    assert s.next_due == date(2027, 2, 20)
    assert work.generate_due(actor=boss, company=company, today=date(2026, 12, 1)) == []  # not due again yet


def test_a_retired_asset_takes_no_new_work(boss, company, asset):
    from apps.accounting.models import FixedAsset
    FixedAsset.objects.unscoped().filter(pk=asset.pk).update(status="retired")
    with pytest.raises(Conflict) as e:
        work.create_order(actor=boss, company=company, asset_id=asset.pk, description="x")
    assert e.value.code == "asset_retired"


def test_over_the_api_and_permissions(api_as, boss, company, asset, make_user, grant, roles):
    a = api_as(boss)
    r = a.post("/api/v1/maintenance/work-orders/", {"company": company.pk, "asset": asset.pk, "description": "Noise from engine"}, format="json")
    assert r.status_code == 201 and r.json()["asset_code"] == "GEN1"
    assert a.post(f"/api/v1/maintenance/work-orders/{r.json()['id']}/complete/", {"labour_cost": "100"}, format="json").json()["status"] == "done"
    a.post("/api/v1/maintenance/schedules/", {"company": company.pk, "asset": asset.pk, "name": "Service", "interval_days": 30, "first_due": "2026-01-01"}, format="json")
    assert a.post("/api/v1/maintenance/schedules/generate-due/", {"company": company.pk}, format="json").json()["created"] == 1
    v = make_user("v@x.com")
    grant(v, roles["viewer"], company)
    assert api_as(v).post("/api/v1/maintenance/work-orders/", {"company": company.pk, "asset": asset.pk, "description": "x"}, format="json").status_code == 403
    with pytest.raises(PermissionFailure):
        work.create_order(actor=v, company=company, asset_id=asset.pk, description="x")
