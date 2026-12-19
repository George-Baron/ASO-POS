# ruff: noqa: F811
"""Step 7: customer credit, holds, discount approval, typed-price rule."""


import pytest
from django.utils import timezone

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalRequest
from apps.core.services import approvals
from apps.sales.models import SalesOrder
from apps.sales.services import credit, receivables, setup
from apps.sales.services import quotes as svc
from apps.sales.tests.conftest import D, accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db
TODAY = lambda: timezone.localdate()  # noqa: E731


def ln(v, qty="1", price="100", disc="0"):
    return svc.DocLineIn(v.pk, D(qty), None if price is None else D(price), D(disc))


@pytest.fixture
def policy(company, boss, roles):
    return approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "sales_order", "name": "so", "min_amount": D(0)},
                                 steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}])


@pytest.fixture
def ar(coa, boss, company, accounts, period):
    from apps.accounting.models import Account
    a = Account.objects.unscoped().create(company=company, code="1150", name="Receivables", type="asset", parent=coa["1000"], is_postable=True)
    receivables.set_receivable_account(actor=boss, company=company, account=a)
    return a


@pytest.fixture
def manager(make_user, roles, grant, company):
    return grant(make_user("somgr@x.com"), roles["approver1"], company).user


def new_order(boss, company, branch_a, v1, key="o1", qty="2", price="100", disc="0", customer=7, **kw):
    return svc.create_order(actor=boss, company=company, branch=branch_a, client_key=key, customer_name="Ada Stores", customer_id=customer,
                            lines=[ln(v1, qty, price, disc)], **kw)[0]


def test_a_cash_customer_is_not_credit_checked(boss, company, branch_a, v1, stocked):
    assert new_order(boss, company, branch_a, v1).status == "open"


def test_an_order_within_the_limit_goes_straight_through(boss, company, branch_a, v1, stocked):
    credit.set_terms(actor=boss, company=company, customer_id=7, credit_limit="1000", terms_days=30)
    assert new_order(boss, company, branch_a, v1).status == "open"


def test_an_order_beyond_the_limit_waits_for_approval_then_opens(ar, boss, manager, policy, company, branch_a, v1, stocked):
    credit.set_terms(actor=boss, company=company, customer_id=7, credit_limit="150", terms_days=30)
    o = new_order(boss, company, branch_a, v1)  # 200 > 150
    assert o.status == "awaiting_approval" and o.hold_reasons == "credit_limit"
    with pytest.raises(Conflict) as e:
        receivables.create_invoice(actor=boss, order=o, client_key="i1", terms_days=30, invoice_date=TODAY())
    assert e.value.code == "awaiting_approval"
    req = ApprovalRequest.objects.unscoped().get(doc_type="sales_order", doc_id=str(o.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    o.refresh_from_db()
    assert o.status == "open"


def test_a_refused_approval_cancels_the_order(boss, manager, policy, company, branch_a, v1, stocked):
    credit.set_terms(actor=boss, company=company, customer_id=7, credit_limit="1", terms_days=30)
    o = new_order(boss, company, branch_a, v1)
    req = ApprovalRequest.objects.unscoped().get(doc_type="sales_order", doc_id=str(o.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="reject", comment="no")
    o.refresh_from_db()
    assert o.status == "cancelled"


def test_no_approval_rule_means_the_order_beyond_limit_is_refused(boss, company, branch_a, v1, stocked):
    credit.set_terms(actor=boss, company=company, customer_id=7, credit_limit="1", terms_days=30)
    with pytest.raises(Conflict) as e:
        new_order(boss, company, branch_a, v1)
    assert e.value.code == "no_approval_policy"
    assert SalesOrder.objects.unscoped().count() == 0


def test_what_is_already_owed_counts_against_the_limit(boss, company, branch_a, v1, stocked, policy):
    credit.set_terms(actor=boss, company=company, customer_id=7, credit_limit="250", terms_days=30)
    first = new_order(boss, company, branch_a, v1, "a")  # 200, fits
    assert first.status == "open"
    second = new_order(boss, company, branch_a, v1, "b", qty="1")  # 200 open + 100 > 250
    assert second.status == "awaiting_approval"


def test_a_customer_on_hold_gets_no_order_and_no_invoice_until_released(ar, boss, company, branch_a, v1, stocked):
    credit.set_terms(actor=boss, company=company, customer_id=7, credit_limit="1000", terms_days=30)
    o = new_order(boss, company, branch_a, v1, "a")
    credit.hold(actor=boss, company=company, customer_id=7, reason="Cheque bounced")
    with pytest.raises(Conflict) as e:
        new_order(boss, company, branch_a, v1, "b")
    assert e.value.code == "customer_on_hold"
    with pytest.raises(Conflict) as e:
        receivables.create_invoice(actor=boss, order=o, client_key="i1", terms_days=30, invoice_date=TODAY())
    assert e.value.code == "customer_on_hold"
    credit.release(actor=boss, company=company, customer_id=7)
    assert new_order(boss, company, branch_a, v1, "c").status == "open"


def test_credit_settings_need_the_permission_and_sane_numbers(boss, company, make_user, roles, grant):
    nobody = grant(make_user("viewer7@x.com"), roles["viewer"], company).user
    with pytest.raises(PermissionFailure):
        credit.set_terms(actor=nobody, company=company, customer_id=1, credit_limit="1", terms_days=1)
    for bad in ("-1", "abc", "1.00001", "NaN"):
        with pytest.raises(ValidationFailure):
            credit.set_terms(actor=boss, company=company, customer_id=1, credit_limit=bad, terms_days=1)
    with pytest.raises(ValidationFailure):
        credit.set_terms(actor=boss, company=company, customer_id=1, credit_limit="1", terms_days=400)
    with pytest.raises(ValidationFailure):
        credit.hold(actor=boss, company=company, customer_id=1, reason=" ")


def test_a_discount_above_the_limit_goes_to_approval_instead_of_being_typed_through(boss, manager, policy, company, branch_a, v1, stocked):
    setup.set_max_discount(actor=boss, company=company, percent="10")
    o = new_order(boss, company, branch_a, v1, disc="25")
    assert o.status == "awaiting_approval" and o.hold_reasons == "discount"
    ok = new_order(boss, company, branch_a, v1, "o2", disc="10")
    assert ok.status == "open"


def test_a_free_typed_price_needs_the_override_permission(boss, company, branch_a, v1, stocked, make_user, grant):
    from apps.core.models import Role
    taker = Role.objects.create(name="OrderTaker", permissions=["sales.order.manage", "core.approval.create"])
    clerk = grant(make_user("clerk7@x.com"), taker, company, branch_a).user
    with pytest.raises(ValidationFailure) as e:
        svc.create_order(actor=clerk, company=company, branch=branch_a, client_key="c1", customer_name="X", lines=[ln(v1, "1", "1")])
    assert e.value.code == "price_override_not_allowed"
    assert new_order(boss, company, branch_a, v1, "boss1", price="1").status == "open"  # admin holds every permission
    allowed = Role.objects.create(name="PriceBoss", permissions=["sales.order.manage", "sales.price.override"])
    ok = grant(make_user("pb7@x.com"), allowed, company, branch_a).user
    assert svc.create_order(actor=ok, company=company, branch=branch_a, client_key="c2", customer_name="X", lines=[ln(v1, "1", "1")])[0].status == "open"
