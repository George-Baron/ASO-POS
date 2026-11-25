"""Offline sync for registered devices: upload a queue of sales, download the catalogue with prices."""

import pytest
from rest_framework.test import APIClient

from apps.catalog.models import Barcode
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy  # noqa: F401
from apps.sales.models import Sale
from apps.sales.services import cashiers
from apps.sales.services import devices as dev
from apps.sales.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
SALES = "/api/v1/devices/sync/sales/"
CATALOG = "/api/v1/devices/sync/catalog/"


def boss_company(user):
    from apps.core.models import Company
    return Company.objects.unscoped().get()


def client(token):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Device {token}")
    return c


@pytest.fixture
def token(boss, till1, accounts, period):  # noqa: F811
    BOSS["u"] = boss
    cashiers.set_pin(actor=boss, company=boss_company(boss), user=boss, pin="739152")
    return dev.register_device(actor=boss, terminal=till1, kind="terminal", name="Tablet")[1]


@pytest.fixture
def display_token(boss, till1):
    BOSS["u"] = boss
    return dev.register_device(actor=boss, terminal=till1, kind="display", name="Screen")[1]


BOSS = {}


def sale(txn, v, qty="1", price="10", paid="10", cashier=None, at="2026-11-15T10:00:00Z"):
    cashier = cashier or BOSS["u"]
    line = {"variant": v.pk, "quantity": qty}
    if price is not None:
        line["unit_price"] = price
    return {"client_txn_id": txn, "sold_at": at, "cashier": cashier.pk, "lines": [line], "payments": [{"method": "cash", "amount": paid}]}


def test_a_queue_of_offline_sales_is_recorded_and_a_replay_adds_nothing(token, boss, v1, stocked, till1):
    body = {"sales": [sale("o-1", v1), sale("o-2", v1, "2", paid="20")]}
    r = client(token).post(SALES, body, format="json")
    assert r.status_code == 200, r.content
    res = r.json()["results"]
    assert [x["client_txn_id"] for x in res] == ["o-1", "o-2"] and [x["status"] for x in res] == ["created", "created"]
    assert res[0]["receipt_no"] == "T01/000001" and res[1]["receipt_no"] == "T01/000002"
    again = client(token).post(SALES, body, format="json").json()["results"]
    assert [x["status"] for x in again] == ["duplicate", "duplicate"] and again[0]["sale_id"] == res[0]["sale_id"]
    assert Sale.objects.unscoped().count() == 2
    assert {s.terminal_id for s in Sale.objects.unscoped().all()} == {till1.pk}  # always the device's own till


def test_one_bad_sale_does_not_block_the_rest_and_says_why(token, boss, v1, stocked):
    body = {"sales": [sale("g-1", v1), sale("bad", v1, paid="3"), sale("g-2", v1)]}
    res = client(token).post(SALES, body, format="json").json()["results"]
    assert [x["status"] for x in res] == ["created", "rejected", "created"]
    assert res[1]["code"] == "payment_mismatch" and res[1]["detail"]
    assert Sale.objects.unscoped().count() == 2


def test_the_cashier_must_exist_and_be_allowed_to_sell_at_that_branch(token, boss, v1, stocked, make_user):
    nobody = make_user("nobody@x.com")  # enrolled with a PIN, but has no role at all
    cashiers.set_pin(actor=boss, company=boss_company(boss), user=nobody, pin="918273")
    stranger = make_user("stranger@x.com")  # may not even be enrolled
    ghost = sale("c-2", v1, cashier=boss)
    ghost["cashier"] = 999999
    res = client(token).post(SALES, {"sales": [sale("c-1", v1, cashier=nobody), ghost, sale("c-3", v1, cashier=stranger)]},
                             format="json").json()["results"]
    assert [(x["status"], x["code"]) for x in res] == [("rejected", "permission_denied"), ("rejected", "unknown_cashier"),
                                                       ("rejected", "cashier_not_enrolled")]
    assert Sale.objects.unscoped().count() == 0


def test_sales_without_a_price_are_priced_by_the_server_and_flagged_when_the_till_differs(
        token, boss, v1, stocked, manager, company, levels, policy):  # noqa: F811
    from datetime import date
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", 10)], start=date(2026, 11, 1))
    res = client(token).post(SALES, {"sales": [sale("p-1", v1, price=None, cashier=boss), sale("p-2", v1, price="7", paid="7", cashier=boss)]},
                             format="json").json()["results"]
    assert [x["status"] for x in res] == ["created", "created"]
    from apps.sales.models import SaleLine
    flags = {ln.sale.client_txn_id: ln.price_differs for ln in SaleLine.objects.unscoped().select_related("sale")}
    assert flags == {"p-1": False, "p-2": True}


def test_limits_and_shape_of_the_batch(token, boss, v1):
    c = client(token)
    assert c.post(SALES, {"sales": []}, format="json").status_code == 400
    assert c.post(SALES, {"sales": [sale(f"x{i}", v1, cashier=boss) for i in range(101)]}, format="json").status_code == 400
    assert c.post(SALES, {}, format="json").status_code == 400


def test_a_display_cannot_upload_sales_but_can_read_the_catalogue(display_token, boss, v1):
    assert client(display_token).post(SALES, {"sales": [sale("d-1", v1, cashier=boss)]}, format="json").status_code == 403
    assert client(display_token).get(CATALOG).status_code == 200


def test_sessions_and_bad_tokens_do_not_open_the_sync_endpoints(boss, token):
    s = APIClient()
    s.force_authenticate(boss)
    assert s.get(CATALOG).status_code in (401, 403) and s.post(SALES, {"sales": []}, format="json").status_code in (401, 403)
    assert client("aso_bogus").get(CATALOG).status_code == 401


def test_a_revoked_till_is_locked_out_of_sync(boss, till1, token):
    d = dev.register_device  # noqa: F841
    from apps.sales.models import Device
    dev.revoke_device(actor=boss, device=Device.objects.unscoped().get(terminal=till1, kind="terminal", revoked_at__isnull=True), reason="lost")
    assert client(token).get(CATALOG).status_code == 401


def test_catalogue_download_has_barcodes_prices_and_pages_by_cursor(
        token, boss, v1, v2, company, manager, levels, policy):  # noqa: F811
    from datetime import date
    Barcode.objects.unscoped().create(company=company, variant=v1, code="6001", is_primary=True)
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", 10)], start=date(2026, 11, 1))
    c = client(token)
    p1 = c.get(CATALOG + "?limit=1").json()
    assert len(p1["results"]) == 1 and p1["next_after"] is not None
    p2 = c.get(CATALOG + f"?limit=1&after={p1['next_after']}").json()
    assert p2["next_after"] is None
    by_sku = {r["sku"]: r for r in p1["results"] + p2["results"]}
    a, b = by_sku[v1.sku], by_sku[v2.sku]
    assert a["barcodes"] == ["6001"] and a["price"] == "10.0000" and a["price_list_id"]
    assert b["price"] is None and b["barcodes"] == []  # no list prices it: the till must not invent one
    assert {"id", "sku", "name", "product_name", "unit", "track_batches", "is_active"} <= set(a)


# --- the office's record of refused sales -------------------------------------------------------------------------

def test_a_refused_sale_is_recorded_for_the_office_and_closes_itself_when_accepted_later(token, boss, v1, stocked, accounts):
    from apps.sales.models import RejectedSale
    c = client(token)
    bad = sale("late-1", v1, paid="3")                         # underpaid: refused
    r1 = c.post(SALES, {"sales": [bad]}, format="json").json()["results"][0]
    assert r1["status"] == "rejected"
    row = RejectedSale.objects.unscoped().get(client_txn_id="late-1")
    assert (row.status, row.code, row.attempts, row.paid_total) == ("open", "payment_mismatch", 1, 3)
    assert row.payload["lines"][0]["variant"] == str(v1.pk) and row.payload["payments"][0]["amount"] == "3.0000"
    c.post(SALES, {"sales": [bad]}, format="json")             # the till retries and is refused again
    row.refresh_from_db()
    assert row.attempts == 2
    fixed = sale("late-1", v1, paid="10")                      # same transaction id, now correct
    assert c.post(SALES, {"sales": [fixed]}, format="json").json()["results"][0]["status"] == "created"
    row.refresh_from_db()
    assert row.status == "resolved" and "receipt" in row.resolution_note


def test_unknown_and_unenrolled_cashiers_are_recorded_too(token, boss, v1, stocked, make_user):
    from apps.sales.models import RejectedSale
    stranger = make_user("nopin@x.com")
    client(token).post(SALES, {"sales": [sale("s-1", v1, cashier=stranger)]}, format="json")
    ghost = sale("s-2", v1)
    ghost["cashier"] = 987654
    client(token).post(SALES, {"sales": [ghost]}, format="json")
    codes = dict(RejectedSale.objects.unscoped().values_list("client_txn_id", "code"))
    assert codes == {"s-1": "cashier_not_enrolled", "s-2": "unknown_cashier"}


def test_staff_review_and_dismiss_a_refused_sale(token, boss, v1, stocked, make_user, roles, grant, company):
    from apps.core.exceptions import DomainError
    from apps.sales.models import RejectedSale
    from apps.sales.services import rejections
    client(token).post(SALES, {"sales": [sale("rv-1", v1, paid="3")]}, format="json")
    row = RejectedSale.objects.unscoped().get()
    c = APIClient()
    c.force_authenticate(boss)
    listed = c.get("/api/v1/sales/rejected/?status=open").json()["results"]
    assert [x["client_txn_id"] for x in listed] == ["rv-1"] and listed[0]["terminal_code"] == "T01" and listed[0]["cashier_name"]
    assert c.post(f"/api/v1/sales/rejected/{row.pk}/dismiss/", {"reason": " "}, format="json").status_code == 400
    assert c.post(f"/api/v1/sales/rejected/{row.pk}/dismiss/", {"reason": "Customer left, goods back on shelf"}, format="json").status_code == 200
    assert c.post(f"/api/v1/sales/rejected/{row.pk}/dismiss/", {"reason": "again"}, format="json").status_code == 409
    # the till is told it was dismissed, and a corrected resend is not recorded behind the manager's back
    again = client(token).post(SALES, {"sales": [sale("rv-1", v1, paid="10")]}, format="json").json()["results"][0]
    assert again["status"] == "dismissed" and again["detail"].startswith("Customer left")
    assert Sale.objects.unscoped().count() == 0
    row.refresh_from_db()
    assert row.status == "dismissed" and row.attempts == 1
    nobody = grant(make_user("v3@x.com"), roles["viewer"], company).user
    with pytest.raises(DomainError):
        rejections.dismiss(actor=nobody, row=row, reason="x")
    v = APIClient()
    v.force_authenticate(nobody)
    assert v.get("/api/v1/sales/rejected/").status_code == 403


def test_receipt_text_is_set_by_staff_and_reaches_the_till_with_the_company_name(token, boss, company, till1, make_user, roles, grant):
    c = APIClient()
    c.force_authenticate(boss)
    put = lambda body: c.put("/api/v1/sales/settings/", {"company": company.pk, **body}, format="json")  # noqa: E731
    assert put({"receipt_header": "12 Market Rd, Lagos\nTel 0800", "receipt_footer": "Thank you"}).status_code == 200
    assert put({"max_discount_percent": "5"}).json()["receipt_header"].startswith("12 Market")   # partial update keeps the rest
    assert put({"receipt_footer": "x" * 301}).status_code == 400
    got = client(token).get("/api/v1/devices/sync/cashiers/").json()
    assert got["receipt"]["header"].startswith("12 Market") and got["receipt"]["footer"] == "Thank you"
    assert got["receipt"]["company_name"] == company.name and got["receipt"]["currency"] and got["max_discount_percent"] == "5.0000"
    nobody = grant(make_user("v4@x.com"), roles["viewer"], company).user
    v = APIClient()
    v.force_authenticate(nobody)
    assert v.put("/api/v1/sales/settings/", {"company": company.pk, "receipt_footer": "hi"}, format="json").status_code == 403
