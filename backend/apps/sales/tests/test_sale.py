import threading
from decimal import Decimal

import pytest
from django.db import connection

from apps.accounting.models import JournalEntry
from apps.accounting.selectors import reports
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent, NumberSequence
from apps.core.models.appendonly import LedgerImmutable
from apps.inventory.models import StockMove, StockQuant
from apps.inventory.services import ledger
from apps.sales.models import Sale, SaleLine, SalePayment
from apps.sales.services import sales as sale_svc
from apps.sales.services import setup
from apps.sales.services.sales import SaleLineIn
from apps.sales.tests.conftest import SOLD_AT, L, P

pytestmark = pytest.mark.django_db
D = Decimal


def counts():
    return (Sale.objects.unscoped().count(), StockMove.objects.unscoped().filter(source_type="sale").count(),
            JournalEntry.objects.unscoped().filter(source_type="sale").count())


def test_sale_writes_sale_stock_and_balanced_journal(sell, till1, v1, v2, coa, branch_a, loc_a1, company, boss):
    sale, created = sell(till1, [L(v1, 2, "10", "7.5"), L(v2, 1, "5")], [P("cash", "21.5"), P("card", "5")])
    assert created
    assert (sale.subtotal, sale.tax_total, sale.total) == (D(25), D("1.5"), D("26.5"))
    assert sale.receipt_no == "T01/000001"
    lines = list(SaleLine.objects.unscoped().filter(sale=sale))
    assert [ln.cost_amount for ln in lines] == [D(12), D(2)]  # FIFO cost from the stock ledger
    assert SalePayment.objects.unscoped().filter(sale=sale).count() == 2
    # stock moved
    q = {x.variant_id: x.quantity for x in StockQuant.objects.unscoped().filter(location=loc_a1)}
    assert q[v1.pk] == D(8) and q[v2.pk] == D(9)
    # journal: Dr cash+bank 26.5, Cr sales 25, Cr VAT 1.5, Dr COGS 14, Cr inventory 14
    e = JournalEntry.objects.unscoped().get(source_type="sale", source_id=str(sale.pk))
    assert e.total_debit == e.total_credit == D("40.5")
    tb = {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}
    assert tb["4100"]["credit"] == D(25) and tb["2100"]["credit"] == D("1.5")
    assert tb["5100"]["debit"] == D(14) and tb["1200"]["credit"] == D(14)
    assert tb["1100"]["debit"] == D("26.5")


def test_replaying_the_same_sale_ten_times_gives_one_of_everything(sell, till1, v1):
    first, created = sell(till1, [L(v1, 1, "10")], [P("cash", "10")])
    assert created
    for _ in range(10):
        again, created = sell(till1, [L(v1, 1, "10")], [P("cash", "10")])
        assert not created and again.pk == first.pk
    assert counts() == (1, 1, 1)
    assert NumberSequence.objects.unscoped().get(doc_type="receipt:T01").next_value == 2


def test_same_txn_id_with_different_content_is_refused(sell, till1, v1):
    sell(till1, [L(v1, 1, "10")], [P("cash", "10")])
    with pytest.raises(Conflict) as e:
        sell(till1, [L(v1, 2, "10")], [P("cash", "20")])
    assert e.value.code == "idempotency_mismatch"
    assert counts() == (1, 1, 1)


def test_same_txn_id_on_another_terminal_is_a_different_sale(sell, till1, till2, v1):
    a, _ = sell(till1, [L(v1, 1, "10")], [P("cash", "10")], txn="same")
    b, created = sell(till2, [L(v1, 1, "10")], [P("cash", "10")], txn="same")
    assert created and a.pk != b.pk


def test_receipt_numbers_are_per_terminal_and_consecutive(sell, till1, till2, v1):
    r = [sell(till1, [L(v1, 1, "10")], [P("cash", "10")], txn="a")[0].receipt_no,
         sell(till2, [L(v1, 1, "10")], [P("cash", "10")], txn="b")[0].receipt_no,
         sell(till1, [L(v1, 1, "10")], [P("cash", "10")], txn="c")[0].receipt_no]
    assert r == ["T01/000001", "T02/000001", "T01/000002"]


def test_failure_rolls_everything_back_and_leaves_no_receipt_gap(sell, till1, v1):
    with pytest.raises(Conflict) as exc:  # only 10 in stock
        sell(till1, [L(v1, 11, "10")], [P("cash", "110")], txn="big")
    assert exc.value.code == "insufficient_stock"
    assert counts() == (0, 0, 0)
    ok, _ = sell(till1, [L(v1, 1, "10")], [P("cash", "10")], txn="ok")
    assert ok.receipt_no == "T01/000001"


def test_no_open_period_refuses_the_sale_and_changes_nothing(boss, accounts, stocked, till1, v1):
    with pytest.raises(ValidationFailure) as e:  # no fiscal period fixture here
        sale_svc.record_sale(actor=boss, terminal=till1, client_txn_id="x", sold_at=SOLD_AT, lines=[L(v1, 1, "10")],
                             payments=[P("cash", "10")])
    assert e.value.code == "no_period"
    assert counts() == (0, 0, 0)


@pytest.mark.parametrize("lines,pays,code", [
    ([], [("cash", "10")], "no_lines"),
    ([("v1", 1, "10")], [], "no_payments"),
    ([("v1", 1, "10")], [("cash", "9")], "payment_mismatch"),
    ([("v1", 1, "10")], [("cash", "11")], "payment_mismatch"),
    ([("v1", 0, "10")], [("cash", "10")], "bad_quantity"),
    ([("v1", 1, "-1")], [("cash", "1")], "bad_price"),
    ([("v1", 1, "0")], [("cash", "1")], "bad_total"),
    ([("v1", 1, "10", "101")], [("cash", "10")], "bad_tax_rate"),
    ([("v1", 1, "10")], [("bitcoin", "10")], "bad_payment_method"),
    ([("v1", 1, "10.00001")], [("cash", "10")], "bad_price"),
])
def test_invalid_sales_are_refused(sell, till1, v1, lines, pays, code):
    ls = [L(v1, *x[1:]) for x in lines]
    with pytest.raises(ValidationFailure) as e:
        sell(till1, ls, [P(m, a) for m, a in pays])
    assert e.value.code == code
    assert counts() == (0, 0, 0)


def test_sale_needs_the_sales_accounts_to_be_set_up(boss, period, stocked, till1, v1):
    with pytest.raises(Conflict) as e:
        sale_svc.record_sale(actor=boss, terminal=till1, client_txn_id="x", sold_at=SOLD_AT, lines=[L(v1, 1, "10")],
                             payments=[P("cash", "10")])
    assert e.value.code == "posting_accounts_missing"


def test_inactive_terminal_cannot_sell(sell, till1, v1):
    from apps.sales.models import Terminal
    Terminal.objects.unscoped().filter(pk=till1.pk).update(is_active=False)
    till1.refresh_from_db()
    with pytest.raises(Conflict) as e:
        sell(till1, [L(v1, 1, "10")], [P("cash", "10")])
    assert e.value.code == "terminal_inactive"


def test_permission_and_branch_scope(sell, till1, v1, make_user, roles, grant, company, branch_b):
    nobody = make_user("n@x.com")
    with pytest.raises(PermissionFailure):
        sell(till1, [L(v1, 1, "10")], [P("cash", "10")], actor=nobody)
    # a cashier of branch B cannot sell on branch A's terminal
    from apps.core.models import Role
    cashier = Role.objects.create(name="Cashier", permissions=["sales.sale.create", "inventory.stock.post",
                                                                "accounting.journal.post"])
    b_user = grant(make_user("b@x.com"), cashier, company, branch_b).user
    with pytest.raises(PermissionFailure):
        sell(till1, [L(v1, 1, "10")], [P("cash", "10")], actor=b_user)
    assert counts() == (0, 0, 0)


def test_sales_rows_are_immutable(sell, till1, v1):
    sale, _ = sell(till1, [L(v1, 1, "10")], [P("cash", "10")])
    with pytest.raises(LedgerImmutable):
        sale.total = D(1)
        sale.save()
    with pytest.raises(LedgerImmutable):
        Sale.objects.unscoped().filter(pk=sale.pk).update(total=1)
    with connection.cursor() as c, pytest.raises(Exception, match="append-only"):
        c.execute("UPDATE sales_sale SET total = 1")


def test_terminal_setup_rules(boss, company, branch_a, branch_b, loc_a1, loc_b1, till1):
    with pytest.raises(Conflict) as e:
        setup.create_terminal(actor=boss, company=company, branch=branch_a, stock_location=loc_a1, code="t01", name="dup")
    assert e.value.code == "duplicate_code"
    with pytest.raises(ValidationFailure) as e:
        setup.create_terminal(actor=boss, company=company, branch=branch_a, stock_location=loc_b1, code="T9", name="x")
    assert e.value.code == "location_branch_mismatch"
    assert AuditEvent.objects.unscoped().filter(action="sales.terminal.create").count() == 1


def test_posting_accounts_validation(boss, company, coa):
    good = dict(cash=coa["1100"], bank=coa["1100"], revenue=coa["4100"], vat_payable=coa["2100"], cogs=coa["5100"],
                inventory=coa["1200"])
    with pytest.raises(ValidationFailure) as e:
        setup.set_posting_accounts(actor=boss, company=company, **{**good, "revenue": coa["5100"]})
    assert e.value.code == "account_type_mismatch"
    with pytest.raises(ValidationFailure) as e:
        setup.set_posting_accounts(actor=boss, company=company, **{**good, "cash": coa["1000"]})  # a group
    assert e.value.code == "account_not_postable"
    with pytest.raises(ValidationFailure) as e:
        setup.set_posting_accounts(actor=boss, company=company, cash=coa["1100"])
    assert e.value.code == "accounts_incomplete"


@pytest.mark.django_db(transaction=True)
def test_concurrent_identical_requests_make_one_sale(sell, till1, v1):
    results, errors = [], []
    barrier = threading.Barrier(6)

    def go():
        try:
            barrier.wait()
            results.append(sell(till1, [L(v1, 1, "10")], [P("cash", "10")], txn="race"))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            connection.close()

    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors
    assert len({r[0].pk for r in results}) == 1 and sum(1 for r in results if r[1]) == 1
    assert counts() == (1, 1, 1)
    assert ledger.stock_value(till1.branch_id, v1.pk) == D(54)


def test_sale_over_http_is_retry_safe(sell, till1, v1, boss):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    body = {"terminal": till1.pk, "client_txn_id": "web-1", "sold_at": "2026-11-15T10:00:00Z",
            "lines": [{"variant": v1.pk, "quantity": "2", "unit_price": "10", "tax_rate": "7.5"}],
            "payments": [{"method": "cash", "amount": "21.5"}]}
    r1 = c.post("/api/v1/sales/sales/", body, format="json")
    assert r1.status_code == 201, r1.content
    r2 = c.post("/api/v1/sales/sales/", body, format="json")
    assert r2.status_code == 200 and r2.json()["id"] == r1.json()["id"]
    assert r1.json()["receipt_no"] == "T01/000001" and len(r1.json()["lines"]) == 1
    bad = c.post("/api/v1/sales/sales/", {**body, "payments": [{"method": "cash", "amount": "1"}]}, format="json")
    assert bad.status_code in (400, 409)
    assert c.get(f"/api/v1/sales/sales/{r1.json()['id']}/").status_code == 200
    assert c.get("/api/v1/sales/terminals/").status_code == 200
    assert counts() == (1, 1, 1)


def test_card_and_transfer_post_to_the_bank_account_and_cash_to_the_cash_account(sell, till1, v1, v2, coa, company, boss, accounts):
    from apps.accounting.models import Account
    bank = Account.objects.unscoped().create(company=company, parent=coa["1000"], code="1110", name="Bank", type="asset", is_postable=True)
    accounts.bank = bank
    accounts.save()
    sell(till1, [L(v1, 1, "10"), L(v2, 1, "10")], [P("cash", "5"), P("card", "9", "AUTH1"), P("transfer", "6", "NIP22")])
    tb = {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}
    assert tb["1100"]["debit"] == D(5)       # only the cash tender
    assert tb["1110"]["debit"] == D(15)      # card + transfer
    refs = {p.method: p.reference for p in SalePayment.objects.unscoped().all()}
    assert refs == {"cash": "", "card": "AUTH1", "transfer": "NIP22"}


# --- discounts ---------------------------------------------------------------------------------------------------

def _limit(boss, company, pct):
    from apps.sales.services import setup as sales_setup
    sales_setup.set_max_discount(actor=boss, company=company, percent=pct)


def test_discounts_are_off_until_a_limit_is_set(sell, till1, v1):
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [SaleLineIn(v1.pk, D(1), D(100), D(0), D(5))], [P("cash", 95)])
    assert e.value.code == "discount_too_high"


def test_discount_reduces_net_then_tax_and_posts_the_discounted_revenue(sell, till1, v1, boss, company):
    _limit(boss, company, "20")
    s, _ = sell(till1, [SaleLineIn(v1.pk, D(2), D(100), D("7.5"), D("10"))], [P("cash", "193.5")])
    ln = SaleLine.objects.unscoped().get(sale=s)
    assert (ln.net_amount, ln.tax_amount, ln.discount_percent, ln.unit_price) == (D(180), D("13.5"), D(10), D(100))
    assert (s.subtotal, s.tax_total, s.total) == (D(180), D("13.5"), D("193.5"))
    tb = {r["code"]: r for r in reports.trial_balance(boss, company.pk)["rows"]}
    assert tb["4100"]["credit"] == D(180)


def test_discount_above_the_limit_or_out_of_range_is_refused_and_exactly_at_it_is_fine(sell, till1, v1, boss, company):
    _limit(boss, company, "10")
    sell(till1, [SaleLineIn(v1.pk, D(1), D(100), D(0), D(10))], [P("cash", 90)], txn="ok")
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [SaleLineIn(v1.pk, D(1), D(100), D(0), D("10.0001"))], [P("cash", 90)], txn="hi")
    assert e.value.code == "discount_too_high"
    for bad in (D(-1), D(101), D("1.00001")):
        with pytest.raises(ValidationFailure) as e:
            sell(till1, [SaleLineIn(v1.pk, D(1), D(100), D(0), bad)], [P("cash", 90)], txn="bad")
        assert e.value.code == "bad_discount"


def test_a_100_percent_discount_cannot_make_a_free_sale(sell, till1, v1, boss, company):
    _limit(boss, company, "100")
    with pytest.raises(ValidationFailure) as e:
        sell(till1, [SaleLineIn(v1.pk, D(1), D(100), D(0), D(100))], [P("cash", 1)])
    assert e.value.code in ("bad_total", "bad_amount")


def test_the_discount_is_part_of_the_idempotency_check(sell, till1, v1, boss, company):
    _limit(boss, company, "20")
    sell(till1, [SaleLineIn(v1.pk, D(1), D(100), D(0), D(10))], [P("cash", 90)], txn="same")
    with pytest.raises(Conflict):
        sell(till1, [SaleLineIn(v1.pk, D(1), D(100), D(0), D(20))], [P("cash", 80)], txn="same")


def test_limit_setting_needs_permission_and_a_sane_value(boss, company, make_user, roles, grant):
    from apps.core.exceptions import DomainError
    from apps.sales.services import setup as sales_setup
    for bad in ("-1", "101", "x", "1.00001"):
        with pytest.raises(ValidationFailure):
            sales_setup.set_max_discount(actor=boss, company=company, percent=bad)
    nobody = grant(make_user("viewer2@x.com"), roles["viewer"], company).user
    with pytest.raises(DomainError):
        sales_setup.set_max_discount(actor=nobody, company=company, percent="5")


def test_settings_api_and_the_till_roster_carry_the_limit(boss, company, till1):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    assert c.get(f"/api/v1/sales/settings/?company={company.pk}").json()["max_discount_percent"] == "0"
    assert c.put("/api/v1/sales/settings/", {"company": company.pk, "max_discount_percent": "12.5"}, format="json").status_code == 200
    assert c.get(f"/api/v1/sales/settings/?company={company.pk}").json()["max_discount_percent"] == "12.5000"
    assert c.put("/api/v1/sales/settings/", {"company": company.pk, "max_discount_percent": "200"}, format="json").status_code == 400


def test_posting_accounts_api_round_trip(boss, company, coa):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    url = f"/api/v1/sales/posting-accounts/?company={company.pk}"
    first = c.get(url).json()
    assert first["complete"] is False and first["roles"]["revenue"]["account"] is None
    assert [o["code"] for o in first["roles"]["revenue"]["options"]] == ["4100"]
    body = {"company": company.pk, "cash": coa["1100"].pk, "bank": coa["1100"].pk, "revenue": coa["4100"].pk,
            "vat_payable": coa["2100"].pk, "cogs": coa["5100"].pk, "inventory": coa["1200"].pk}
    r = c.put("/api/v1/sales/posting-accounts/", body, format="json")
    assert r.status_code == 200 and r.json()["complete"] is True
    assert r.json()["roles"]["revenue"]["account"]["code"] == "4100"
    bad = c.put("/api/v1/sales/posting-accounts/", {**body, "revenue": coa["5100"].pk}, format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "account_type_mismatch"
    assert c.put("/api/v1/sales/posting-accounts/", {**body, "cash": 999999}, format="json").json()["code"] == "unknown_account"


def test_posting_accounts_api_needs_the_setup_permission(company, roles, make_user, grant):
    from rest_framework.test import APIClient
    viewer = grant(make_user("viewer3@x.com"), roles["viewer"], company).user
    c = APIClient()
    c.force_authenticate(viewer)
    assert c.get(f"/api/v1/sales/posting-accounts/?company={company.pk}").status_code == 403
