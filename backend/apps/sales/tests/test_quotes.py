# ruff: noqa: F811
"""Quotations and orders: draft editing, the status ladder, expiry, one-time conversion, fulfil/cancel, VAT, discount limit, scope."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.sales.models import Quotation, SalesOrder, SalesOrderLine
from apps.sales.services import quotes as svc
from apps.sales.services import setup
from apps.sales.tests.conftest import D, accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db
TODAY = lambda: timezone.localdate()  # noqa: E731


def ln(v, qty="1", price="100", disc="0"):
    return svc.DocLineIn(v.pk, D(qty), None if price is None else D(price), D(disc))


@pytest.fixture
def quote(boss, company, branch_a, v1, v2):
    def _q(key="k1", **kw):
        d = dict(actor=boss, company=company, branch=branch_a, client_key=key, customer_name="Ada Stores",
                 valid_until=TODAY() + timedelta(days=7), lines=[ln(v1, "2", "100"), ln(v2, "1", "40")])
        d.update(kw)
        return svc.create_quotation(**d)[0]
    return _q


def test_a_quotation_is_priced_numbered_and_starts_as_a_draft(quote):
    q = quote()
    assert q.status == "draft" and q.reference.startswith("QUO/")
    assert (q.subtotal, q.tax_total, q.total) == (D(240), D(0), D(240))
    from apps.sales.models import QuotationLine
    lines = list(QuotationLine.objects.unscoped().filter(quotation=q).order_by("line_no"))
    assert [x.line_no for x in lines] == [1, 2]


def test_the_same_client_key_returns_the_same_quotation(boss, company, branch_a, v1, quote):
    a = quote("same")
    b, created = svc.create_quotation(actor=boss, company=company, branch=branch_a, client_key="same", customer_name="X",
                                      valid_until=TODAY() + timedelta(days=1), lines=[ln(v1)])
    assert b.pk == a.pk and created is False
    assert Quotation.objects.unscoped().count() == 1


def test_vat_follows_the_product_class_when_switched_on(boss, company, v1, v2, quote):
    setup.set_vat(actor=boss, company=company, enabled=True, rate="7.5")
    v2.product.vat_class = "exempt"
    v2.product.save()
    q = quote()
    assert (q.subtotal, q.tax_total, q.total) == (D(240), D(15), D(255))


def test_a_discount_over_the_company_limit_is_refused_and_one_inside_is_applied(boss, company, v1, quote):
    setup.set_max_discount(actor=boss, company=company, percent="10")
    with pytest.raises(ValidationFailure) as e:
        quote("d1", lines=[ln(v1, "1", "100", "15")])
    assert e.value.code == "discount_too_high"
    assert quote("d2", lines=[ln(v1, "1", "100", "10")]).total == D(90)


def test_a_product_with_no_price_and_no_typed_price_is_refused(v1, quote):
    with pytest.raises(ValidationFailure) as e:
        quote("np", lines=[ln(v1, "1", None)])
    assert e.value.code == "no_price"


@pytest.mark.parametrize("bad", [dict(lines=[]), dict(customer_name="  "), dict(valid_until=TODAY() - timedelta(days=1))])
def test_bad_input_is_refused(quote, bad):
    with pytest.raises(ValidationFailure):
        quote("bad", **bad)


def test_a_draft_can_be_edited_but_a_sent_quotation_cannot(boss, v1, quote):
    q = quote()
    q = svc.update_quotation(actor=boss, quotation=q, customer_name="Ada Stores 2", valid_until=q.valid_until, lines=[ln(v1, "3", "50")])
    assert q.total == D(150) and q.customer_name == "Ada Stores 2"
    svc.send_quotation(actor=boss, quotation=q)
    with pytest.raises(Conflict) as e:
        svc.update_quotation(actor=boss, quotation=q, customer_name="x", valid_until=q.valid_until, lines=[ln(v1)])
    assert e.value.code == "not_draft"


def test_the_ladder_draft_sent_accepted_and_no_skipping(boss, quote):
    q = quote()
    with pytest.raises(Conflict):
        svc.accept_quotation(actor=boss, quotation=q)  # not sent yet
    assert svc.send_quotation(actor=boss, quotation=q).status == "sent"
    assert svc.accept_quotation(actor=boss, quotation=q).status == "accepted"
    with pytest.raises(Conflict):
        svc.decline_quotation(actor=boss, quotation=q, reason="late")  # accepted cannot be declined


def test_decline_needs_a_reason_and_is_kept(boss, quote):
    q = quote()
    with pytest.raises(ValidationFailure):
        svc.decline_quotation(actor=boss, quotation=q, reason=" ")
    q = svc.decline_quotation(actor=boss, quotation=q, reason="Went elsewhere")
    assert (q.status, q.decline_reason) == ("declined", "Went elsewhere")


def test_an_expired_quotation_shows_expired_and_cannot_be_sent_or_accepted(boss, quote):
    q = quote()
    svc.send_quotation(actor=boss, quotation=q)
    Quotation.objects.unscoped().filter(pk=q.pk).update(valid_until=TODAY() - timedelta(days=1))
    q.refresh_from_db()
    assert svc.shown_status(q) == "expired"
    with pytest.raises(Conflict) as e:
        svc.accept_quotation(actor=boss, quotation=q)
    assert e.value.code == "expired"


def test_converting_makes_one_order_with_the_same_lines_and_prices_and_is_idempotent(boss, quote):
    q = quote()
    svc.send_quotation(actor=boss, quotation=q)
    svc.accept_quotation(actor=boss, quotation=q)
    o, created = svc.convert_to_order(actor=boss, quotation=q)
    again, created2 = svc.convert_to_order(actor=boss, quotation=q)
    assert created and not created2 and again.pk == o.pk
    assert o.reference.startswith("SO/") and o.total == D(240) and o.status == "open"
    assert SalesOrder.objects.unscoped().count() == 1
    assert SalesOrderLine.objects.unscoped().filter(order=o).count() == 2
    q.refresh_from_db()
    assert q.status == "ordered"


def test_only_an_accepted_quotation_can_become_an_order(boss, quote):
    q = quote()
    with pytest.raises(Conflict) as e:
        svc.convert_to_order(actor=boss, quotation=q)
    assert e.value.code == "not_accepted"


def test_an_order_can_be_taken_directly_and_replays_by_key(boss, company, branch_a, v1):
    kw = dict(actor=boss, company=company, branch=branch_a, client_key="o1", customer_name="Walk-in", lines=[ln(v1, "1", "100")])
    o, c1 = svc.create_order(**kw)
    o2, c2 = svc.create_order(**kw)
    assert c1 and not c2 and o2.pk == o.pk
    with pytest.raises(ValidationFailure):
        svc.create_order(**{**kw, "client_key": "o2", "promised_date": TODAY() - timedelta(days=2)})


def test_fulfil_and_cancel_close_an_open_order_once(boss, company, branch_a, v1):
    mk = lambda k: svc.create_order(actor=boss, company=company, branch=branch_a, client_key=k, customer_name="C", lines=[ln(v1)])[0]  # noqa: E731
    a, b = mk("a"), mk("b")
    assert svc.fulfil_order(actor=boss, order=a, note="Collected").status == "fulfilled"
    with pytest.raises(Conflict):
        svc.cancel_order(actor=boss, order=a, reason="oops")
    with pytest.raises(ValidationFailure):
        svc.cancel_order(actor=boss, order=b, reason="")
    assert svc.cancel_order(actor=boss, order=b, reason="Customer changed mind").closing_note == "Customer changed mind"


def test_people_without_the_permission_cannot_write_or_close(make_user, grant, roles, company, branch_a, boss, v1, quote):
    q = quote()
    nobody = make_user()
    grant(nobody, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        svc.send_quotation(actor=nobody, quotation=q)
    with pytest.raises(PermissionFailure):
        svc.create_order(actor=nobody, company=company, branch=branch_a, client_key="z", customer_name="C", lines=[ln(v1)])


def test_a_branch_from_another_company_is_refused(boss, company, other_company, v1):
    from apps.core.models import Branch
    foreign = Branch.objects.unscoped().create(company=other_company, code="X", name="X")
    with pytest.raises(ValidationFailure):
        svc.create_quotation(actor=boss, company=company, branch=foreign, client_key="f", customer_name="C",
                             valid_until=TODAY() + timedelta(days=1), lines=[ln(v1)])
