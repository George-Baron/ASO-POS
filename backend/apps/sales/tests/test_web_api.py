# ruff: noqa: F811
"""The online shop over HTTP: public pages need no login, the webhook needs a valid signature, and staff screens are permissioned."""

import hashlib
import hmac
import json

import pytest
from rest_framework.test import APIClient

from apps.inventory.tests.test_pricing import levels, manager, policy  # noqa: F401
from apps.sales.models import Sale, WebOrder
from apps.sales.services import paystack
from apps.sales.tests.conftest import D, accounts, stocked, till1  # noqa: F401
from apps.sales.tests.test_web import CUST, calls, shop, sk  # noqa: F401

pytestmark = pytest.mark.django_db


def body(v, key="k1", qty="2", **kw):
    return {"client_key": key, "name": CUST["name"], "phone": CUST["phone"], "email": CUST["email"], "address": CUST["address"],
            "lines": [{"variant": v.pk, "quantity": qty}], **kw}


def webhook(client, sk, ref, amount, status="success", event="charge.success", sig=None):
    raw = json.dumps({"event": event, "data": {"reference": ref, "status": status, "amount": amount, "currency": "NGN"}}).encode()
    good = hmac.new(sk.encode(), raw, hashlib.sha512).hexdigest()
    return client.post("/api/v1/store/paystack-webhook/", data=raw, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=good if sig is None else sig)


def test_public_shopper_journey_without_logging_in(company, shop, sk, v1, monkeypatch):
    c = APIClient()
    cat = c.get(f"/api/v1/store/{company.code}/products/").json()
    assert cat["products"][0]["sku"] == v1.sku and cat["products"][0]["price"] == "10.0000"
    r = c.post(f"/api/v1/store/{company.code}/checkout/", body(v1), format="json")
    assert r.status_code == 201, r.content
    out = r.json()
    assert out["payment_url"].startswith("https://paystack.test/pay/") and out["total"] == "20.0000"
    assert c.post(f"/api/v1/store/{company.code}/checkout/", body(v1), format="json").status_code == 200  # same key
    ref, tok = out["order"], out["token"]
    pending = c.get(f"/api/v1/store/{company.code}/orders/{ref}/?token={tok}")
    monkeypatch.setattr(paystack, "verify", lambda r: {"status": "abandoned", "amount": 2000, "currency": "NGN"})
    assert pending.status_code == 200 and pending.json()["paid"] is False
    assert c.get(f"/api/v1/store/{company.code}/orders/{ref}/?token=wrong").status_code == 404
    assert c.get(f"/api/v1/store/{company.code}/orders/{ref}/").status_code == 404
    assert webhook(c, sk, ref, 2000).json()["result"] == "paid"
    paid = c.get(f"/api/v1/store/{company.code}/orders/{ref}/?token={tok}").json()
    assert paid["paid"] is True and paid["status"] == "paid" and "posting_error" not in paid and "customer_email" not in paid
    assert Sale.objects.unscoped().count() == 1


def test_webhook_rejects_a_bad_signature_and_ignores_other_events(company, shop, sk, v1):
    c = APIClient()
    ref = c.post(f"/api/v1/store/{company.code}/checkout/", body(v1), format="json").json()["order"]
    assert webhook(c, sk, ref, 2000, sig="0" * 128).status_code == 401
    assert webhook(c, sk, ref, 2000, sig="").status_code == 401
    assert WebOrder.objects.unscoped().get(paystack_reference=ref).status == "pending_payment"
    assert webhook(c, sk, ref, 2000, event="transfer.success").json()["result"] == "ignored"
    assert webhook(c, sk, ref, 1, status="success").json()["result"] == "amount_mismatch"
    assert webhook(c, sk, ref, 2000).json()["result"] == "paid"
    assert webhook(c, sk, ref, 2000).json()["result"] == "already_paid"
    assert Sale.objects.unscoped().count() == 1


def test_a_closed_or_unknown_shop_is_a_404_and_bad_carts_are_clear(company, shop, v1, v2):
    c = APIClient()
    assert c.get("/api/v1/store/NOPE/products/").status_code == 404
    bad = c.post(f"/api/v1/store/{company.code}/checkout/", body(v1, email="x"), format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "bad_email"
    assert c.post(f"/api/v1/store/{company.code}/checkout/", body(v1, key="big", qty="500"), format="json").json()["code"] == "out_of_stock"


def test_staff_screens_need_permission_and_drive_the_order(api_as, make_user, grant, roles, boss, company, shop, sk, v1, till1):
    c = APIClient()
    ref = c.post(f"/api/v1/store/{company.code}/checkout/", body(v1), format="json").json()["order"]
    webhook(c, sk, ref, 2000)
    staff = api_as(boss)
    rows = staff.get("/api/v1/sales/web-orders/").json()["results"]
    assert rows[0]["status"] == "paid" and rows[0]["receipt_no"] and rows[0]["lines"]
    oid = rows[0]["id"]
    assert staff.post(f"/api/v1/sales/web-orders/{oid}/dispatch/").json()["status"] == "dispatched"
    assert staff.post(f"/api/v1/sales/web-orders/{oid}/deliver/").json()["status"] == "delivered"
    s = staff.get(f"/api/v1/sales/store-settings/?company={company.pk}").json()
    assert s["enabled"] and s["paystack_configured"] and s["shop_path"] == f"/shop/{company.code}" and any(t["id"] == till1.pk for t in s["terminals"])
    off = staff.put("/api/v1/sales/store-settings/", {"company": company.pk, "enabled": False}, format="json").json()
    assert off["enabled"] is False
    assert APIClient().get(f"/api/v1/store/{company.code}/products/").status_code == 404
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    n = api_as(nobody)
    assert n.get("/api/v1/sales/web-orders/").status_code == 403
    assert n.get(f"/api/v1/sales/store-settings/?company={company.pk}").status_code == 403
