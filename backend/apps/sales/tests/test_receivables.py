# ruff: noqa: F811
"""Customer invoices and receipts: posting, one live invoice per order, part receipts, reversals, idempotency, permissions."""

from datetime import date, timedelta

import pytest

from apps.accounting.models import Account, JournalEntry
from apps.accounting.selectors import reports
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.sales.models import SalesInvoice
from apps.sales.services import quotes as qsvc
from apps.sales.services import receivables as svc
from apps.sales.services import setup
from apps.sales.tests.conftest import D, accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db
DAY = date(2026, 11, 15)


@pytest.fixture
def ar(coa, boss, company, accounts):
    a = Account.objects.unscoped().create(company=company, code="1150", name="Receivables", type="asset", parent=coa["1000"], is_postable=True)
    svc.set_receivable_account(actor=boss, company=company, account=a)
    return a


@pytest.fixture
def order(boss, company, branch_a, v1, v2, period):
    def _o(key="o1"):
        return qsvc.create_order(actor=boss, company=company, branch=branch_a, client_key=key, customer_name="Ada Stores",
                                 lines=[qsvc.DocLineIn(v1.pk, D(2), D(100)), qsvc.DocLineIn(v2.pk, D(1), D(40))])[0]
    return _o


def tb(boss, company):
    return {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}


def net(row):
    return D(row["debit"]) - D(row["credit"])


def inv(boss, order, key="i1", terms=30, day=DAY):
    return svc.create_invoice(actor=boss, order=order, invoice_date=day, terms_days=terms, client_key=key)[0]


def test_an_invoice_posts_what_is_owed_revenue_and_vat_and_sets_the_due_date(boss, company, ar, order):
    setup.set_vat(actor=boss, company=company, enabled=True, rate="7.5")
    o = order()
    i = inv(boss, o)
    assert i.reference.startswith("INV/") and i.total == o.total == D(258) and i.tax_total == D(18)
    assert i.due_date == DAY + timedelta(days=30)
    t = tb(boss, company)
    assert net(t["1150"]) == i.total and -net(t["4100"]) == i.subtotal and -net(t["2100"]) == i.tax_total


def test_without_a_receivable_account_invoicing_is_refused(boss, order, accounts):
    with pytest.raises(Conflict) as e:
        inv(boss, order())
    assert e.value.code == "receivable_account_missing"


def test_an_order_has_one_live_invoice_and_can_be_invoiced_again_after_a_reversal(boss, ar, order):
    o = order()
    i = inv(boss, o)
    with pytest.raises(Conflict) as e:
        inv(boss, o, key="i2")
    assert e.value.code == "already_invoiced"
    svc.reverse_invoice(actor=boss, invoice=i, reason="Wrong customer")
    assert inv(boss, o, key="i3").pk != i.pk


def test_a_cancelled_order_cannot_be_invoiced(boss, ar, order):
    o = order()
    qsvc.cancel_order(actor=boss, order=o, reason="no")
    with pytest.raises(Conflict) as e:
        inv(boss, o)
    assert e.value.code == "order_cancelled"


def test_same_key_replays_and_a_different_request_on_the_key_conflicts(boss, ar, order):
    o = order()
    a, c1 = svc.create_invoice(actor=boss, order=o, invoice_date=DAY, terms_days=30, client_key="k")
    b, c2 = svc.create_invoice(actor=boss, order=o, invoice_date=DAY, terms_days=30, client_key="k")
    assert a.pk == b.pk and c1 and not c2
    with pytest.raises(Conflict) as e:
        svc.create_invoice(actor=boss, order=o, invoice_date=DAY, terms_days=60, client_key="k")
    assert e.value.code == "idempotency_conflict"
    assert SalesInvoice.objects.unscoped().count() == 1


@pytest.mark.parametrize("terms", [-1, 366, True])
def test_bad_terms_are_refused(boss, ar, order, terms):
    with pytest.raises(ValidationFailure):
        inv(boss, order(), terms=terms)


def test_part_receipts_reduce_what_is_owed_and_overpaying_is_refused(boss, company, ar, order, coa):
    i = inv(boss, order())  # 240
    cash = coa["1100"]
    r1, _ = svc.receive_payment(actor=boss, invoice=i, deposited_to=cash, amount="100", received_at=DAY, client_key="r1")
    assert svc.paid_amount(i.pk) == D(100)
    with pytest.raises(ValidationFailure) as e:
        svc.receive_payment(actor=boss, invoice=i, deposited_to=cash, amount="150", received_at=DAY, client_key="r2")
    assert e.value.code == "overpayment"
    svc.receive_payment(actor=boss, invoice=i, deposited_to=cash, amount="140", received_at=DAY, client_key="r3")
    t = tb(boss, company)
    assert net(t["1150"]) == 0 and net(t["1100"]) == 240
    assert r1.reference.startswith("RCT/")


def test_receipt_replay_and_bad_deposit_account(boss, ar, order, coa):
    i = inv(boss, order())
    a, c1 = svc.receive_payment(actor=boss, invoice=i, deposited_to=coa["1100"], amount="50", received_at=DAY, client_key="r")
    b, c2 = svc.receive_payment(actor=boss, invoice=i, deposited_to=coa["1100"], amount="50", received_at=DAY, client_key="r")
    assert a.pk == b.pk and c1 and not c2
    with pytest.raises(ValidationFailure) as e:
        svc.receive_payment(actor=boss, invoice=i, deposited_to=coa["4100"], amount="10", received_at=DAY, client_key="r9")
    assert e.value.code == "bad_deposit_account"
    for bad in ("0", "-5", "abc"):
        with pytest.raises(ValidationFailure):
            svc.receive_payment(actor=boss, invoice=i, deposited_to=coa["1100"], amount=bad, received_at=DAY, client_key="x" + bad)


def test_an_invoice_with_receipts_cannot_be_reversed_until_they_are(boss, company, ar, order, coa):
    i = inv(boss, order())
    r, _ = svc.receive_payment(actor=boss, invoice=i, deposited_to=coa["1100"], amount="40", received_at=DAY, client_key="r")
    with pytest.raises(Conflict) as e:
        svc.reverse_invoice(actor=boss, invoice=i, reason="x")
    assert e.value.code == "has_receipts"
    with pytest.raises(ValidationFailure):
        svc.reverse_receipt(actor=boss, receipt=r, reason=" ")
    svc.reverse_receipt(actor=boss, receipt=r, reason="Bounced")
    assert svc.paid_amount(i.pk) == 0
    with pytest.raises(Conflict):
        svc.reverse_receipt(actor=boss, receipt=r, reason="again")
    svc.reverse_invoice(actor=boss, invoice=i, reason="Cancelled deal")
    t = tb(boss, company)
    assert net(t["1150"]) == 0 and net(t["4100"]) == 0 and net(t["1100"]) == 0
    with pytest.raises(Conflict) as e:
        svc.receive_payment(actor=boss, invoice=i, deposited_to=coa["1100"], amount="10", received_at=DAY, client_key="late")
    assert e.value.code == "invoice_reversed"
    assert JournalEntry.objects.unscoped().filter(source_type="sales_invoice").count() >= 1


def test_without_permission_nothing_can_be_done(make_user, grant, roles, company, ar, order, coa):
    o = order()
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        svc.create_invoice(actor=nobody, order=o, invoice_date=DAY, terms_days=0, client_key="z")


def test_bucket_edges():
    assert [svc.bucket_for(d) for d in (-5, 0, 1, 30, 31, 60, 61, 90, 91)] == ["current", "current", "1_30", "1_30", "31_60", "31_60", "61_90", "61_90", "over_90"]
