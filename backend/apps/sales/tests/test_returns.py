"""Customer returns: approval, stock back at original cost, reversed revenue and tax, refund limits, idempotency."""

from datetime import UTC, datetime

import pytest
from rest_framework.test import APIClient

from apps.accounting.selectors import reports
from apps.core.exceptions import Conflict, DomainError, ValidationFailure
from apps.core.models import ApprovalRequest
from apps.core.services import approvals
from apps.core.tests.conftest import grant, make_user, roles  # noqa: F401
from apps.inventory.models import StockQuant
from apps.sales.models import SaleLine, SaleReturn
from apps.sales.services import returns as rt
from apps.sales.services import shifts as sh
from apps.sales.tests.conftest import D, L, P, accounts, sell, stocked, till1  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def policy(company, boss, roles):  # noqa: F811
    return approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "sale_return", "name": "ret", "min_amount": D(0)},
                                 steps=[{"order": 1, "name": "Manager", "approver_role": roles["approver1"]}])


@pytest.fixture
def manager(make_user, roles, grant, company):  # noqa: F811
    return grant(make_user("rmgr@x.com"), roles["approver1"], company).user


@pytest.fixture
def sale(sell, till1, v1, v2):  # noqa: F811
    """2 x I1 @10 (7.5% tax) and 1 x I2 @5: net 25, tax 1.5, total 26.5. Paid 21.5 cash and 5 card."""
    s, _ = sell(till1, [L(v1, 2, "10", "7.5"), L(v2, 1, "5")], [P("cash", "21.5"), P("card", "5")])
    return s


def line_of(sale, variant):
    return SaleLine.objects.unscoped().get(sale=sale, variant=variant)


def raise_return(boss, sale, v, qty, method="cash", key="k1", reason="Faulty"):
    return rt.create_return(actor=boss, sale=sale, client_key=key, reason=reason, refund_method=method,
                            lines=[rt.ReturnLineIn(line_of(sale, v).pk, D(qty))])


def approve(ret, boss, manager):
    rt.submit_return(actor=boss, ret=ret)
    req = ApprovalRequest.objects.unscoped().get(doc_type="sale_return", doc_id=str(ret.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    ret.refresh_from_db()
    return ret


def test_full_flow_puts_stock_back_at_original_cost_and_reverses_the_sale(boss, manager, policy, sale, v1, loc_a1, company):  # noqa: F811
    ret, created = raise_return(boss, sale, v1, "1")
    assert created and (ret.subtotal, ret.tax_total, ret.total_value) == (D(10), D("0.75"), D("10.75"))
    assert ret.reference.startswith("RET")
    before = {x.variant_id: x.quantity for x in StockQuant.objects.unscoped().filter(location=loc_a1)}
    approve(ret, boss, manager)
    done, ran = rt.complete_return(actor=boss, ret=ret)
    assert ran and done.status == "completed" and done.cost_total == D(6)
    after = {x.variant_id: x.quantity for x in StockQuant.objects.unscoped().filter(location=loc_a1)}
    assert after[v1.pk] == before[v1.pk] + 1
    tb = {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}
    net = lambda c: tb[c]["debit"] - tb[c]["credit"]  # noqa: E731
    assert net("4100") == D(-15)             # 25 sold - 10 returned
    assert net("2100") == D("-0.75")         # 1.5 - 0.75
    assert net("1100") == D("15.75")         # 26.5 in - 10.75 out
    assert net("5100") == D(8) and net("1200") == D(-8)  # cost 14 - 6 back into stock


def test_complete_needs_approval_and_a_replay_changes_nothing(boss, manager, policy, sale, v1, loc_a1):  # noqa: F811
    ret, _ = raise_return(boss, sale, v1, "1")
    with pytest.raises(Conflict) as e:
        rt.complete_return(actor=boss, ret=ret)
    assert e.value.code == "not_approved"
    approve(ret, boss, manager)
    rt.complete_return(actor=boss, ret=ret)
    q1 = StockQuant.objects.unscoped().get(location=loc_a1, variant=v1).quantity
    _, ran = rt.complete_return(actor=boss, ret=ret)
    assert ran is False and StockQuant.objects.unscoped().get(location=loc_a1, variant=v1).quantity == q1


def test_submitting_fails_closed_without_an_approval_policy(boss, sale, v1):  # noqa: F811
    ret, _ = raise_return(boss, sale, v1, "1")
    with pytest.raises(DomainError) as e:
        rt.submit_return(actor=boss, ret=ret)
    assert e.value.code == "no_approval_policy"


def test_quantities_are_limited_to_what_is_left_counting_pending_returns(boss, sale, v1):  # noqa: F811
    raise_return(boss, sale, v1, "1", key="a")
    with pytest.raises(ValidationFailure) as e:
        raise_return(boss, sale, v1, "1.0001", key="b")
    assert e.value.code == "over_return"
    r2, _ = raise_return(boss, sale, v1, "1", key="c")  # the last unit takes the exact remainder: 20 net / 1.5 tax in total
    assert (r2.subtotal, r2.tax_total) == (D(10), D("0.75"))
    with pytest.raises(ValidationFailure):
        raise_return(boss, sale, v1, "0.0001", key="d")


def test_a_cancelled_return_frees_its_quantity(boss, sale, v1):  # noqa: F811
    r, _ = raise_return(boss, sale, v1, "2", key="a")
    rt.cancel_return(actor=boss, ret=r, reason="changed mind")
    raise_return(boss, sale, v1, "2", key="b")


def test_odd_quantities_never_leave_a_rounding_remainder(boss, sell, till1, v1):  # noqa: F811
    s, _ = sell(till1, [L(v1, 3, "10", "7.5")], [P("cash", "32.25")], txn="odd")
    a, _ = raise_return(boss, s, v1, "1", key="a")
    b, _ = raise_return(boss, s, v1, "1", key="b")
    c, _ = raise_return(boss, s, v1, "1", key="c")
    assert a.subtotal + b.subtotal + c.subtotal == D(30) and a.tax_total + b.tax_total + c.tax_total == D("2.25")


def test_refund_method_limited_to_what_the_customer_paid_that_way(boss, sale, v1, v2):  # noqa: F811
    with pytest.raises(ValidationFailure) as e:
        raise_return(boss, sale, v1, "1", method="bank", key="a")  # 10.75 by card but only 5 was paid by card
    assert e.value.code == "refund_exceeds_payment"
    ok, _ = raise_return(boss, sale, v2, "1", method="bank", key="b")  # 5 net, no tax: exactly the card payment
    assert ok.total_value == D(5)
    with pytest.raises(ValidationFailure):
        rt.create_return(actor=boss, sale=sale, client_key="c", reason="x", refund_method="bank",
                         lines=[rt.ReturnLineIn(line_of(sale, v1).pk, D("0.5"))])  # card is used up by the pending return


def test_create_is_idempotent_and_a_different_body_under_the_same_key_conflicts(boss, sale, v1, v2):  # noqa: F811
    a, c1 = raise_return(boss, sale, v1, "1", key="k")
    b, c2 = raise_return(boss, sale, v1, "1", key="k")
    assert (c1, c2, a.pk == b.pk) == (True, False, True) and SaleReturn.objects.unscoped().count() == 1
    with pytest.raises(Conflict) as e:
        raise_return(boss, sale, v2, "1", key="k")
    assert e.value.code == "idempotency_conflict"


def test_validation(boss, sale, v1):  # noqa: F811
    for kw in ({"reason": " "}, {"key": ""}, {"method": "gold"}):
        with pytest.raises(ValidationFailure):
            raise_return(boss, sale, v1, "1", **{"key": "k", **kw})
    with pytest.raises(ValidationFailure):
        rt.create_return(actor=boss, sale=sale, client_key="z", reason="x", refund_method="cash", lines=[])
    with pytest.raises(ValidationFailure) as e:
        rt.create_return(actor=boss, sale=sale, client_key="y", reason="x", refund_method="cash", lines=[rt.ReturnLineIn(999999, D(1))])
    assert e.value.code == "not_on_sale"


def test_a_user_without_the_permission_is_refused(sale, v1, make_user, roles, grant, company):  # noqa: F811
    nobody = grant(make_user("cashier@x.com"), roles["viewer"], company).user
    with pytest.raises(DomainError):
        raise_return(nobody, sale, v1, "1")


def test_cash_refunds_leave_the_drawer_count(boss, manager, policy, sale, v1, till1):  # noqa: F811
    t = datetime(2026, 11, 15, 9, tzinfo=UTC)
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=t, opening_float="50")
    ret, _ = raise_return(boss, sale, v1, "1")
    approve(ret, boss, manager)
    rt.complete_return(actor=boss, ret=ret)
    from django.utils import timezone
    s, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=timezone.now(), counted_cash="60.75")
    assert s.expected_cash == D(50) + D("21.5") - D("10.75") and s.variance == 0


def test_http_flow(boss, manager, policy, sale, v1):  # noqa: F811
    c, m = APIClient(), APIClient()
    c.force_authenticate(boss)
    m.force_authenticate(manager)
    body = {"sale": sale.pk, "client_key": "http1", "reason": "Wrong size", "refund_method": "cash",
            "lines": [{"sale_line": line_of(sale, v1).pk, "quantity": "1"}]}
    r = c.post("/api/v1/sales/returns/", body, format="json")
    assert r.status_code == 201 and r.json()["total_value"] == "10.7500" and r.json()["lines"][0]["sku"]
    assert c.post("/api/v1/sales/returns/", body, format="json").status_code == 200
    rid = r.json()["id"]
    assert c.post(f"/api/v1/sales/returns/{rid}/complete/", {}, format="json").status_code == 409
    assert c.post(f"/api/v1/sales/returns/{rid}/submit/", {}, format="json").status_code == 200
    req = ApprovalRequest.objects.unscoped().get(doc_type="sale_return", doc_id=str(rid))
    assert m.post(f"/api/v1/approvals/{req.pk}/approve/", {}, format="json").status_code == 200
    done = c.post(f"/api/v1/sales/returns/{rid}/complete/", {}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "completed"
    assert c.get(f"/api/v1/sales/returns/?sale={sale.pk}").json()["results"][0]["status"] == "completed"
    assert APIClient().get("/api/v1/sales/returns/").status_code in (401, 403)


def test_sale_lookup_by_receipt_shows_what_is_still_returnable(boss, sale, v1, v2):  # noqa: F811
    c = APIClient()
    c.force_authenticate(boss)
    raise_return(boss, sale, v1, "1")
    rows = c.get(f"/api/v1/sales/sales/?receipt={sale.receipt_no.lower()}").json()["results"]
    assert [r["id"] for r in rows] == [sale.pk]
    left = {ln["sku"]: ln["returnable"] for ln in rows[0]["lines"]}
    assert left[v1.sku] == "1.0000" and left[v2.sku] == "1.0000" and "id" in rows[0]["lines"][0]
    assert c.get("/api/v1/sales/sales/?receipt=nope").json()["results"] == []
    assert c.get("/api/v1/sales/sales/").json()["results"][0]["lines"][0]["returnable"] is None
