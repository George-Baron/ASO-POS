"""Supplier bills and payments: three-way match, price variance control, posting, reversal and overpayment."""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounting.models import Account, JournalLine
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import Role
from apps.purchasing.models import GoodsReceiptLine, SupplierBill
from apps.purchasing.services import bills, receiving, setup
from apps.purchasing.tests.conftest import *  # noqa: F401,F403
from apps.purchasing.tests.test_receiving import RL, grn

pytestmark = pytest.mark.django_db
D = Decimal
INV = date(2026, 11, 16)


@pytest.fixture
def ap(company, boss, coa, accounts):  # noqa: F811
    a = lambda code, name, typ: Account.objects.unscoped().create(company=company, code=code, name=name, type=typ)  # noqa: E731
    payable, variance, bank = a("2200", "Accounts payable", "liability"), a("5200", "Purchase price variance", "expense"), a("1150", "Bank", "asset")
    setup.set_purchasing_accounts(actor=boss, company=company, inventory=coa["1200"], grni=coa["2100"], payable=payable, price_variance=variance)
    return {"payable": payable, "variance": variance, "bank": bank}


@pytest.fixture
def receipt(boss, po, loc_a1, ap, v1):  # noqa: F811
    return grn(boss, po, loc_a1, [RL(v1, 10)])


def rline(receipt):
    return GoodsReceiptLine.objects.unscoped().filter(receipt=receipt).first()


def bill(boss, receipt, qty="10", cost="100", key="b1", inv="INV-1", **kw):
    return bills.create_bill(actor=boss, company=receipt.company, branch=receipt.branch, supplier=receipt.supplier, supplier_invoice_no=inv,
                             invoice_date=INV, client_key=key, lines=[bills.BillLineIn(rline(receipt).pk, D(qty), D(cost))], **kw)


def net(account):
    t = JournalLine.objects.unscoped().filter(account=account)
    return sum((x.debit - x.credit for x in t), D(0))


def test_a_matching_bill_clears_the_accrual_and_creates_what_we_owe(boss, receipt, ap, coa):
    b = bill(boss, receipt)
    assert (b.total, b.variance_total) == (D(1000), D(0))
    assert net(coa["2100"]) == D(0)  # the receipt accrual (credit 1000) is cleared by the bill (debit 1000)
    assert net(ap["payable"]) == D(-1000)
    assert b.due_date == INV  # supplier terms are 0 days


def test_billing_the_same_invoice_or_the_same_goods_twice_is_refused(boss, receipt, ap):
    bill(boss, receipt)
    with pytest.raises(Conflict) as e:
        bill(boss, receipt, key="b2")  # same invoice number
    assert e.value.code == "duplicate_invoice"
    with pytest.raises(ValidationFailure) as e2:
        bill(boss, receipt, key="b3", inv="INV-2")  # all 10 already billed
    assert e2.value.code == "over_billing"


def test_a_retry_with_the_same_key_returns_the_same_bill(boss, receipt, ap):
    a = bill(boss, receipt)
    assert bill(boss, receipt).pk == a.pk and SupplierBill.objects.unscoped().count() == 1
    with pytest.raises(Conflict) as e:
        bill(boss, receipt, qty="5")
    assert e.value.code == "idempotency_conflict"


def test_a_price_different_from_the_receipt_needs_the_variance_right_and_is_booked_to_variance(company, boss, receipt, ap, make_user, grant, roles):
    clerk_role = Role.objects.create(name="AP clerk", permissions=["purchasing.bill.create", "purchasing.bill.view"])
    clerk = grant(make_user("clerk@x.com"), clerk_role, company).user
    with pytest.raises(PermissionFailure):
        bills.create_bill(actor=clerk, company=company, branch=receipt.branch, supplier=receipt.supplier, supplier_invoice_no="INV-9", invoice_date=INV,
                          client_key="c1", lines=[bills.BillLineIn(rline(receipt).pk, D(10), D(105))])
    b = bill(boss, receipt, cost="105")  # boss holds every right
    assert (b.total, b.variance_total) == (D(1050), D(50))
    assert net(ap["variance"]) == D(50) and net(ap["payable"]) == D(-1050)


def test_a_cheaper_invoice_credits_variance(boss, receipt, ap):
    b = bill(boss, receipt, cost="90")
    assert b.variance_total == D(-100) and net(ap["variance"]) == D(-100)


def test_bills_need_the_payable_account_and_a_variance_needs_its_account(company, boss, accounts, po, loc_a1, v1):
    r = grn(boss, po, loc_a1, [RL(v1, 10)])
    with pytest.raises(Conflict) as e:
        bill(boss, r)
    assert e.value.code == "payable_account_missing"
    setup.set_purchasing_accounts(actor=boss, company=company, inventory=accounts.inventory, grni=accounts.grni,
                                  payable=Account.objects.unscoped().create(company=company, code="2200", name="AP", type="liability"))
    with pytest.raises(Conflict) as e2:
        bill(boss, r, cost="101")
    assert e2.value.code == "variance_account_missing"
    assert bill(boss, r).total == D(1000)


def test_payments_part_pay_then_refuse_overpayment_and_follow_the_bill(boss, receipt, ap):
    b = bill(boss, receipt)
    p1 = bills.pay_bill(actor=boss, bill=b, paid_from=ap["bank"], amount="400", paid_at=INV, client_key="p1", payment_ref="TRF-1")
    assert bills.paid_amount(b.pk) == D(400) and net(ap["bank"]) == D(-400) and net(ap["payable"]) == D(-600)
    assert bills.pay_bill(actor=boss, bill=b, paid_from=ap["bank"], amount="400", paid_at=INV, client_key="p1", payment_ref="TRF-1").pk == p1.pk
    with pytest.raises(ValidationFailure) as e:
        bills.pay_bill(actor=boss, bill=b, paid_from=ap["bank"], amount="700", paid_at=INV, client_key="p2")
    assert e.value.code == "overpayment"
    bills.pay_bill(actor=boss, bill=b, paid_from=ap["bank"], amount="600", paid_at=INV, client_key="p3")
    assert net(ap["payable"]) == D(0)


def test_payment_must_come_from_an_asset_account(boss, receipt, ap):
    b = bill(boss, receipt)
    with pytest.raises(ValidationFailure) as e:
        bills.pay_bill(actor=boss, bill=b, paid_from=ap["payable"], amount="10", paid_at=INV, client_key="p1")
    assert e.value.code == "bad_paid_from"


def test_a_bill_with_payments_cannot_be_reversed_until_they_are(boss, receipt, ap, coa):
    b = bill(boss, receipt)
    p = bills.pay_bill(actor=boss, bill=b, paid_from=ap["bank"], amount="1000", paid_at=INV, client_key="p1")
    with pytest.raises(Conflict) as e:
        bills.reverse_bill(actor=boss, bill=b, reason="wrong")
    assert e.value.code == "has_payments"
    bills.reverse_payment(actor=boss, payment=p, reason="bounced")
    assert net(ap["bank"]) == D(0)
    bills.reverse_bill(actor=boss, bill=b, reason="wrong supplier")
    assert net(ap["payable"]) == D(0) and net(coa["2100"]) == D(-1000)  # the accrual is back, waiting for the right bill
    assert bills.billed_quantity(rline(receipt).pk) == D(0)
    bill(boss, receipt, key="b9", inv="INV-1B")  # the goods can be billed again
    with pytest.raises(Conflict) as e2:
        bills.reverse_bill(actor=boss, bill=b, reason="again")
    assert e2.value.code == "already_reversed"


def test_a_billed_receipt_cannot_be_reversed_and_a_reversed_one_cannot_be_billed(boss, receipt, ap):
    b = bill(boss, receipt)
    with pytest.raises(Conflict) as e:
        receiving.reverse_receipt(actor=boss, receipt=receipt, reason="oops")
    assert e.value.code == "receipt_billed"
    bills.reverse_bill(actor=boss, bill=b, reason="undo")
    receiving.reverse_receipt(actor=boss, receipt=receipt, reason="oops")
    with pytest.raises(Conflict) as e2:
        bill(boss, receipt, key="b5", inv="INV-5")
    assert e2.value.code == "receipt_reversed"


def test_due_date_follows_the_supplier_terms(company, boss, receipt, ap, supplier):
    from apps.purchasing.models import Supplier
    Supplier.objects.unscoped().filter(pk=supplier.pk).update(payment_terms_days=30)
    receipt.supplier.refresh_from_db()
    assert bill(boss, receipt).due_date == date(2026, 12, 16)


def test_unprivileged_users_cannot_pay_or_reverse(company, boss, receipt, ap, make_user):
    b = bill(boss, receipt)
    nobody = make_user("n2@x.com")
    with pytest.raises(PermissionFailure):
        bills.pay_bill(actor=nobody, bill=b, paid_from=ap["bank"], amount="1", paid_at=INV, client_key="x")
    with pytest.raises(PermissionFailure):
        bills.reverse_bill(actor=nobody, bill=b, reason="x")


def test_the_api_enters_pays_ages_and_reverses_a_bill(company, boss, receipt, ap, api_as):
    c = api_as(boss)
    body = {"company": company.pk, "branch": receipt.branch_id, "supplier": receipt.supplier_id, "supplier_invoice_no": "API-1", "invoice_date": "2026-11-16",
            "client_key": "api-b1", "lines": [{"receipt_line": rline(receipt).pk, "quantity": "10", "unit_cost": "100"}]}
    made = c.post("/api/v1/purchasing/bills/", body, format="json")
    assert made.status_code == 201, made.content
    bid = made.json()["id"]
    assert (made.json()["status"], made.json()["outstanding"]) == ("unpaid", "1000.0000")
    assert c.post("/api/v1/purchasing/bills/", body, format="json").status_code == 200  # a retry
    pay = c.post("/api/v1/purchasing/payments/", {"bill": bid, "paid_from": ap["bank"].pk, "amount": "250", "paid_at": "2026-11-17", "client_key": "api-p1"}, format="json")
    assert pay.status_code == 201, pay.content
    again = c.get(f"/api/v1/purchasing/bills/{bid}/").json()
    assert (again["status"], again["outstanding"]) == ("part_paid", "750.0000")
    aging = c.get("/api/v1/purchasing/bills/aging/?as_of=2026-12-20").json()
    assert aging["buckets"]["31_60"] == "750.0000" and aging["total"] == "750.0000"
    assert c.post(f"/api/v1/purchasing/bills/{bid}/reverse/", {"reason": "x"}, format="json").status_code == 409  # has a payment
    assert c.post(f"/api/v1/purchasing/payments/{pay.json()['id']}/reverse/", {"reason": "bounced"}, format="json").status_code == 200
    assert c.post(f"/api/v1/purchasing/bills/{bid}/reverse/", {"reason": "wrong"}, format="json").json()["status"] == "reversed"
