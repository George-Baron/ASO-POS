# ruff: noqa: F811
"""Landed cost: spread over a receipt, raises the cost of stock on hand, expenses the part already sold, reversal-only."""

from decimal import Decimal

import pytest

from apps.accounting.models import JournalLine
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.inventory.models import StockLayer, StockMoveLine
from apps.inventory.services import ledger
from apps.inventory.tests.conftest import issue  # noqa: F401
from apps.purchasing.models import LandedCost
from apps.purchasing.services import landed, receiving
from apps.purchasing.tests.conftest import *  # noqa: F401,F403
from apps.purchasing.tests.test_receiving import RL, grn

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def receipt(boss, po, loc_a1, accounts, v1, v2):
    return grn(boss, po, loc_a1, [RL(v1, 10), RL(v2, 5)])  # 10 x 100 + 5 x 40 = 1200


def cost(v):
    return {x.unit_cost for x in StockLayer.objects.unscoped().filter(variant=v)}


def add(boss, company, receipt, coa, key="lc1", amount="120", method="value", charge="freight", **kw):
    d = dict(actor=boss, company=company, receipt=receipt, client_key=key, charge_type=charge, amount=amount, method=method, credit_account=coa["2100"])
    d.update(kw)
    return landed.post_landed_cost(**d)


def gl(code):
    return sum((ln.debit - ln.credit for ln in JournalLine.objects.unscoped().filter(account__code=code)), D(0))


def test_a_charge_spread_by_value_raises_the_cost_of_the_stock_and_the_books_agree(boss, company, receipt, coa, v1, v2, branch_a):
    lc, created = add(boss, company, receipt, coa)
    assert created and lc.reference.startswith("LC/") and (lc.inventory_value, lc.expensed_value) == (D(120), D(0))
    assert (cost(v1), cost(v2)) == ({D(110)}, {D(44)})  # 100 of 120 to the item worth 1000, 20 to the one worth 200
    assert ledger.stock_value(branch_a.pk) == D(1320) == gl("1200")  # stock value and the ledger still agree
    assert gl("2100") == D(-1320)  # the receipt accrual (1200) plus this charge (120), both credited to the same stand-in account
    assert ledger.verify_projection() == []


def test_spreading_by_quantity_uses_units_not_value(boss, company, receipt, coa, v1, v2):
    add(boss, company, receipt, coa, amount="150", method="quantity")  # 15 units, 10 each
    assert (cost(v1), cost(v2)) == ({D(110)}, {D(50)})


def test_a_later_sale_uses_the_new_cost(boss, company, receipt, coa, v1, loc_a1, move):
    add(boss, company, receipt, coa)
    m = issue(move, v1, loc_a1, 1)
    assert StockMoveLine.objects.unscoped().get(move=m).unit_cost == D(110)


def test_stock_already_sold_is_expensed_and_needs_a_cost_of_sales_account(boss, company, receipt, coa, v1, loc_a1, move, branch_a):
    issue(move, v1, loc_a1, 4)  # 4 of 10 gone
    with pytest.raises(ValidationFailure) as e:
        add(boss, company, receipt, coa)
    assert e.value.code == "expense_account_required"
    assert cost(v1) == {D(100)} and LandedCost.objects.unscoped().count() == 0  # nothing half-done
    lc, _ = add(boss, company, receipt, coa, expense_account=coa["5100"])
    assert (lc.inventory_value, lc.expensed_value) == (D(80), D(40))  # 60 of v1's 100 stays in stock, 40 for the 4 sold; v2 all 20 in stock
    assert gl("5100") == D(40) and cost(v1) == {D(110)}
    assert ledger.stock_value(branch_a.pk) == D(600 + 200 + 80)  # 6 x 110 + 5 x 44 (the 4 issued here posted no sale journal, so the GL is not compared)
    assert gl("1200") == D(1200 + 80)


def test_the_same_key_replays_and_a_different_charge_under_it_is_refused(boss, company, receipt, coa):
    a, c1 = add(boss, company, receipt, coa)
    b, c2 = add(boss, company, receipt, coa)
    assert c1 and not c2 and a.pk == b.pk and LandedCost.objects.unscoped().count() == 1
    with pytest.raises(Conflict) as e:
        add(boss, company, receipt, coa, amount="121")
    assert e.value.code == "key_reused"


@pytest.mark.parametrize("bad,code", [
    (dict(amount="0"), "bad_amount"), (dict(amount="-5"), "bad_amount"), (dict(amount="abc"), "bad_amount"), (dict(amount="1.00001"), "bad_amount"),
    (dict(charge="nope"), "bad_charge_type"), (dict(method="nope"), "bad_method"), (dict(charge="other"), "description_required"),
    (dict(credit_account=None), "unknown_account"), (dict(key=" "), "client_key_required")])
def test_bad_input_is_refused(boss, company, receipt, coa, bad, code):
    kw = dict(bad)
    key = kw.pop("key", "lcx")
    if "charge" in kw:
        kw["charge"] = kw["charge"]
    with pytest.raises(ValidationFailure) as e:
        add(boss, company, receipt, coa, key=key, **kw)
    assert e.value.code == code


def test_accounts_must_be_the_right_kind(boss, company, receipt, coa):
    with pytest.raises(ValidationFailure) as e:
        add(boss, company, receipt, coa, credit_account=coa["4100"])  # income cannot be credited here
    assert e.value.code == "account_type_mismatch"
    with pytest.raises(ValidationFailure) as e:
        add(boss, company, receipt, coa, key="k2", expense_account=coa["1100"])
    assert e.value.code == "account_type_mismatch"


def test_reversing_restores_cost_and_books_once_and_needs_a_reason(boss, company, receipt, coa, v1, v2, branch_a):
    lc, _ = add(boss, company, receipt, coa)
    with pytest.raises(ValidationFailure):
        landed.reverse_landed_cost(actor=boss, landed_cost=lc, reason=" ")
    landed.reverse_landed_cost(actor=boss, landed_cost=lc, reason="Wrong shipment")
    assert (cost(v1), cost(v2)) == ({D(100)}, {D(40)}) and ledger.stock_value(branch_a.pk) == D(1200) == gl("1200")
    with pytest.raises(Conflict) as e:
        landed.reverse_landed_cost(actor=boss, landed_cost=lc, reason="again")
    assert e.value.code == "already_reversed"


def test_it_cannot_be_reversed_after_some_of_the_stock_has_gone(boss, company, receipt, coa, v1, loc_a1, move):
    lc, _ = add(boss, company, receipt, coa)
    issue(move, v1, loc_a1, 1)
    with pytest.raises(Conflict) as e:
        landed.reverse_landed_cost(actor=boss, landed_cost=lc, reason="late")
    assert e.value.code == "stock_moved_since" and cost(v1) == {D(110)}


def test_a_receipt_with_landed_cost_cannot_be_reversed_until_that_is(boss, company, receipt, coa):
    lc, _ = add(boss, company, receipt, coa)
    with pytest.raises(Conflict) as e:
        receiving.reverse_receipt(actor=boss, receipt=receipt, reason="oops")
    assert e.value.code == "receipt_has_landed_cost"
    landed.reverse_landed_cost(actor=boss, landed_cost=lc, reason="first")
    receiving.reverse_receipt(actor=boss, receipt=receipt, reason="now fine")
    with pytest.raises(Conflict) as e:
        add(boss, company, receipt, coa, key="after")
    assert e.value.code == "receipt_reversed"


def test_people_without_the_permission_cannot_add_landed_cost(make_user, grant, roles, company, receipt, coa):
    nobody = make_user("v@x.com")
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        add(nobody, company, receipt, coa)
