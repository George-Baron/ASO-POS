# ruff: noqa: F811
"""The online shop: server pricing, stock check, idempotent checkout, Paystack confirmation, posting like a till sale, staff steps."""

import hashlib
import hmac

import pytest

from apps.core.exceptions import Conflict, NotFound, PermissionFailure, ValidationFailure
from apps.inventory.models import StockQuant
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy, pr  # noqa: F401
from apps.sales.models import PaymentEventLog, Sale, WebOrder
from apps.sales.services import paystack, setup
from apps.sales.services import web as svc
from apps.sales.tests.conftest import D, accounts, stocked, till1  # noqa: F401
from apps.sales.tests.test_sale_pricing import EARLY  # noqa: F401

pytestmark = pytest.mark.django_db
CUST = dict(name="Ada Obi", phone="08030000000", email="ada@example.com", address="12 Marina Road, Lagos")


@pytest.fixture
def sk(settings):
    settings.PAYSTACK_SECRET_KEY = "sk_test_secret"
    settings.FRONTEND_URL = "https://shop.test"
    return settings.PAYSTACK_SECRET_KEY


@pytest.fixture
def calls(monkeypatch, sk):
    seen = []

    def init(**kw):
        seen.append(kw)
        return {"authorization_url": "https://paystack.test/pay/" + kw["reference"], "access_code": "ac"}
    monkeypatch.setattr(paystack, "init_transaction", init)
    return seen


@pytest.fixture
def shop(boss, company, till1, v1, v2, period, accounts, stocked, levels, policy, manager, calls):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(10)), ItemIn(v1.pk, "fixed", D(8), D(5))], start=EARLY)
    v1.product.online = True
    v1.product.save()
    return svc.set_store(actor=boss, company=company, enabled=True, terminal_id=till1.pk, service_user_id=boss.pk)


def order(company, key="k1", qty="2", variant=None, zone_id=None, **kw):
    lines = [svc.CartLine(variant.pk, qty)]  # the API hands over whatever was typed
    o, url, created = svc.checkout(company_code=company.code, client_key=key, lines=lines, zone_id=zone_id, **{**CUST, **kw})
    return o, url, created


def pay(o, status="success", amount=None, currency="NGN"):
    return svc.confirm_payment(reference=o.paystack_reference, status=status, amount_kobo=int(o.total * 100) if amount is None else amount, currency=currency)


def on_hand(v, loc):
    return StockQuant.objects.unscoped().get(variant=v, location=loc).quantity


def test_the_shop_is_closed_until_switched_on(company, v1):
    with pytest.raises(NotFound):
        svc.catalogue(company.code)


def test_catalogue_lists_online_products_with_the_server_price_and_stock(company, shop, v1, v2):
    c = svc.catalogue(company.code)
    assert [p["sku"] for p in c["products"]] == [v1.sku]  # v2 is not online
    p = c["products"][0]
    assert p["price"] == "10.0000" and p["in_stock"] and p["max_quantity"] == "10.0000"


def test_checkout_prices_on_the_server_and_asks_paystack_in_kobo(company, shop, calls, v1):
    o, url, created = order(company, qty="5", variant=v1)  # 5 or more is the 8 tier
    assert created and o.total == D(40) and o.status == "pending_payment"
    assert "/" not in o.paystack_reference and url.endswith(o.paystack_reference)
    k = calls[-1]
    assert k["amount_kobo"] == 4000 * 1 and k["email"] == "ada@example.com" and k["currency"] == "NGN"
    assert k["callback_url"].startswith("https://shop.test/shop/") and o.public_token in k["callback_url"]


def test_vat_is_added_when_the_company_charges_it(boss, company, shop, v1):
    setup.set_vat(actor=boss, company=company, enabled=True, rate="7.5")
    o, _, _ = order(company, qty="2", variant=v1)
    assert (o.subtotal, o.tax_total, o.total) == (D(20), D("1.5"), D("21.5"))


@pytest.mark.parametrize("bad,code", [(dict(email="nope"), "bad_email"), (dict(phone="x"), "bad_phone"), (dict(name=" "), "name_required"),
                                      (dict(address="a"), "address_required")])
def test_customer_details_are_checked(company, shop, v1, bad, code):
    with pytest.raises(ValidationFailure) as e:
        order(company, variant=v1, **bad)
    assert e.value.code == code


def test_cart_problems_are_refused(company, shop, v1, v2):
    with pytest.raises(Conflict) as e:
        order(company, qty="11", variant=v1)
    assert e.value.code == "out_of_stock"
    with pytest.raises(ValidationFailure) as e:
        order(company, variant=v2)  # not an online product
    assert e.value.code == "unknown_item"
    for q in ("0", "-1", "abc"):
        with pytest.raises(ValidationFailure):
            order(company, qty=q, variant=v1)
    with pytest.raises(ValidationFailure):
        svc.checkout(company_code=company.code, client_key="e", lines=[], **CUST)


def test_checkout_without_paystack_set_up_is_refused(company, shop, v1, settings):
    settings.PAYSTACK_SECRET_KEY = ""
    with pytest.raises(Conflict) as e:
        order(company, variant=v1)
    assert e.value.code == "paystack_not_configured"


def test_a_repeated_checkout_returns_the_same_order_and_a_changed_cart_conflicts(company, shop, v1):
    a, _, c1 = order(company, key="same", variant=v1)
    b, _, c2 = order(company, key="same", variant=v1)
    assert a.pk == b.pk and c1 and not c2 and WebOrder.objects.unscoped().count() == 1
    with pytest.raises(Conflict) as e:
        order(company, key="same", qty="3", variant=v1)
    assert e.value.code == "idempotency_conflict"


def test_payment_marks_the_order_paid_and_posts_a_sale_once(company, shop, v1, loc_a1):
    o, _, _ = order(company, variant=v1)
    assert pay(o) == "paid"
    o = WebOrder.objects.unscoped().get(pk=o.pk)
    assert o.status == "paid" and o.sale_id and o.posting_error == ""
    sale = Sale.objects.unscoped().get(pk=o.sale_id)
    assert sale.total == D(20) and on_hand(v1, loc_a1) == D(8)
    assert pay(o) == "already_paid" and Sale.objects.unscoped().count() == 1 and on_hand(v1, loc_a1) == D(8)
    assert PaymentEventLog.objects.filter(reference=o.paystack_reference, outcome="paid").count() == 1


def test_a_wrong_amount_or_currency_does_not_pay_the_order(company, shop, v1):
    o, _, _ = order(company, variant=v1)
    assert pay(o, amount=100) == "amount_mismatch"
    assert pay(o, currency="USD") == "amount_mismatch"
    o = WebOrder.objects.unscoped().get(pk=o.pk)
    assert o.status == "pending_payment" and o.sale_id is None and "expected" in o.payment_issue


def test_failed_unknown_and_late_messages_change_nothing(company, shop, v1, boss):
    o, _, _ = order(company, variant=v1)
    assert pay(o, status="failed") == "not_success"
    assert svc.confirm_payment(reference="nope", status="success", amount_kobo=1, currency="NGN") == "unknown_order"
    assert WebOrder.objects.unscoped().get(pk=o.pk).status == "pending_payment"
    svc.cancel_unpaid(actor=boss, order=o, reason="Customer left")
    assert pay(o) == "already_paid"
    assert "Refund the customer" in WebOrder.objects.unscoped().get(pk=o.pk).payment_issue


def test_if_the_stock_ran_out_before_payment_the_order_is_paid_but_waits_to_be_posted_then_retries(boss, company, shop, v1, loc_a1, branch_a):
    from apps.inventory.services.ledger import Line, post_move
    o, _, _ = order(company, qty="8", variant=v1)
    post_move(actor=boss, company=company, branch=branch_a, move_type="issue", source_type="t", source_id="steal",
              lines=[Line(variant_id=v1.pk, quantity=D(5), from_location_id=loc_a1.pk)])
    assert pay(o) == "paid"
    o = WebOrder.objects.unscoped().get(pk=o.pk)
    assert o.status == "paid" and o.sale_id is None and o.posting_error
    with pytest.raises(Conflict) as e:
        svc.dispatch_order(actor=boss, order=o)
    assert e.value.code == "not_posted"
    post_move(actor=boss, company=company, branch=branch_a, move_type="receipt", source_type="t", source_id="back",
              lines=[Line(variant_id=v1.pk, quantity=D(10), to_location_id=loc_a1.pk, unit_cost=D(6))])
    o = svc.retry_posting(actor=boss, order=o)
    assert o.sale_id and o.posting_error == ""
    assert svc.dispatch_order(actor=boss, order=o).status == "dispatched"
    assert svc.deliver_order(actor=boss, order=o).status == "delivered"
    with pytest.raises(Conflict):
        svc.deliver_order(actor=boss, order=o)


def test_only_an_unpaid_order_can_be_cancelled_here(boss, company, shop, v1):
    a, _, _ = order(company, key="a", variant=v1)
    b, _, _ = order(company, key="b", variant=v1)
    with pytest.raises(ValidationFailure):
        svc.cancel_unpaid(actor=boss, order=a, reason=" ")
    assert svc.cancel_unpaid(actor=boss, order=a, reason="Customer left").status == "cancelled"
    pay(b)
    with pytest.raises(Conflict) as e:
        svc.cancel_unpaid(actor=boss, order=WebOrder.objects.unscoped().get(pk=b.pk), reason="x")
    assert e.value.code == "bad_transition"


def test_returning_from_paystack_verifies_with_paystack_not_the_browser(company, shop, v1, monkeypatch):
    o, _, _ = order(company, variant=v1)
    monkeypatch.setattr(paystack, "verify", lambda ref: {"status": "success", "amount": 2000, "currency": "NGN", "reference": ref})
    assert svc.verify_and_confirm(o).status == "paid"
    o2, _, _ = order(company, key="k2", variant=v1)
    monkeypatch.setattr(paystack, "verify", lambda ref: {"status": "abandoned", "amount": 2000, "currency": "NGN"})
    assert svc.verify_and_confirm(o2).status == "pending_payment"
    def boom(ref):
        raise Conflict("down", code="paystack_unreachable")
    monkeypatch.setattr(paystack, "verify", boom)
    assert svc.verify_and_confirm(o2).status == "pending_payment"


def test_signature_check(sk):
    body = b'{"event":"charge.success"}'
    good = hmac.new(sk.encode(), body, hashlib.sha512).hexdigest()
    assert paystack.signature_ok(body, good) and paystack.signature_ok(body, good.upper())
    assert not paystack.signature_ok(body, "0" * 128) and not paystack.signature_ok(body + b" ", good) and not paystack.signature_ok(body, "")


def test_the_shop_cannot_be_switched_on_with_a_user_who_cannot_post(boss, company, till1, make_user, grant, roles, accounts):
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    with pytest.raises(ValidationFailure) as e:
        svc.set_store(actor=boss, company=company, enabled=True, terminal_id=till1.pk, service_user_id=nobody.pk)
    assert e.value.code == "service_user_cannot_post"
    with pytest.raises(ValidationFailure):
        svc.set_store(actor=boss, company=company, enabled=True, terminal_id=None, service_user_id=boss.pk)
    with pytest.raises(PermissionFailure):
        svc.set_store(actor=nobody, company=company, enabled=False, terminal_id=None, service_user_id=None)
