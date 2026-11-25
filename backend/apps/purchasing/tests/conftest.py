from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from apps.accounting.tests.conftest import coa, period  # noqa: F401
from apps.core.models import ApprovalRequest
from apps.core.services import approvals
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.inventory.tests.conftest import boss, loc_a1, loc_b1, move, unit, v1, v2, vneg  # noqa: F401
from apps.purchasing.services import orders, setup, suppliers

D = Decimal
RECEIVED_AT = datetime(2026, 11, 15, 9, 0, tzinfo=UTC)  # inside the test period (2026-11)
ORDER_DATE = date(2026, 11, 14)


@pytest.fixture
def accounts(company, boss, coa, period):  # noqa: F811
    # the sample chart has no GRNI account: a liability account stands in for it
    return setup.set_purchasing_accounts(actor=boss, company=company, inventory=coa["1200"], grni=coa["2100"])


@pytest.fixture
def policy(company, boss, roles):  # noqa: F811
    return approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "purchase_order", "name": "po", "min_amount": D(0)},
                                 steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}])


@pytest.fixture
def manager(make_user, roles, grant, company):
    return grant(make_user("pmgr@x.com"), roles["approver1"], company).user


@pytest.fixture
def supplier(company, boss):  # noqa: F811
    return suppliers.create_supplier(actor=boss, company=company, code="SUP1", name="Lagos Wholesale Ltd")


def approve_po(po, boss, manager):  # noqa: F811
    orders.submit_order(actor=boss, order=po)
    req = ApprovalRequest.objects.unscoped().get(doc_type="purchase_order", doc_id=str(po.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    po.refresh_from_db()
    return po


@pytest.fixture
def po(company, branch_a, boss, manager, supplier, policy, v1, v2):  # noqa: F811
    o = orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(10), D(100)), orders.OrderLineIn(v2.pk, D(5), D(40))])
    return approve_po(o, boss, manager)
