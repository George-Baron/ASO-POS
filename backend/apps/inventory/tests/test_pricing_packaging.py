"""Pricing per pack (doc 28): own price rules per packaging, cost x factor, tiers in packs, below-cost, history."""

from decimal import Decimal

import pytest

from apps.catalog.services import packaging as pk
from apps.core.exceptions import ValidationFailure
from apps.inventory.models import PriceHistory, PriceListItem
from apps.inventory.pricing import selectors as sel
from apps.inventory.pricing import services as pr
from apps.inventory.pricing.lookup import resolve_price
from apps.inventory.pricing.services import ItemIn
from apps.inventory.tests.conftest import receive
from apps.inventory.tests.test_pricing import TODAY, levels, live, manager, policy  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture(autouse=True)
def _approval_policy(policy):
    return policy


@pytest.fixture
def stocked(move, v1, loc_a1):
    receive(move, v1, loc_a1, 100, 100)  # cost 100 per piece


@pytest.fixture
def dozen(boss, v1):
    return pk.create_packaging(actor=boss, variant=v1, name="Dozen", code="DOZ", factor=12)


@pytest.fixture
def pack12(boss, v1):
    return pk.create_packaging(actor=boss, variant=v1, name="Pack of 12", code="P12", factor=12)


def price(company, v, **kw):
    return resolve_price(company.pk, v.pk, on_date=TODAY, **kw)


def test_a_pack_has_its_own_price_and_the_pieces_price_is_separate(boss, manager, company, levels, v1, stocked, dozen):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150)), ItemIn(v1.pk, "fixed", D(1700), packaging_id=dozen.pk)])
    piece = price(company, v1)
    pack = price(company, v1, packaging_id=dozen.pk)
    assert piece.unit_price == D(150) and piece.packaging_id is None and piece.factor == D(1)
    assert pack.unit_price == D(1700) and pack.packaging_id == dozen.pk and pack.factor == D(12) and not pack.derived
    assert pack.price_list_name == "L"  # the result names the rule that decided it


def test_a_pack_and_a_dozen_with_the_same_factor_have_different_prices_and_changing_one_never_changes_the_other(
        boss, manager, company, levels, v1, stocked, dozen, pack12):
    old = live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150)),
               ItemIn(v1.pk, "fixed", D(1700), packaging_id=dozen.pk), ItemIn(v1.pk, "fixed", D(1750), packaging_id=pack12.pk)])
    assert price(company, v1, packaging_id=dozen.pk).unit_price == D(1700)
    assert price(company, v1, packaging_id=pack12.pk).unit_price == D(1750)
    rev = pr.revise_price_list(actor=boss, price_list=old)  # a new draft with the same items
    items = [ItemIn(i.variant_id, i.method, D(1600) if i.packaging_id == dozen.pk else i.value, i.min_quantity, i.packaging_id)
             for i in PriceListItem.objects.unscoped().filter(price_list=rev)]
    assert any(i.packaging_id == pack12.pk for i in items)  # the revision carried the pack prices over
    pr.replace_items(actor=boss, price_list=rev, items=items)
    from apps.core.models import ApprovalRequest
    from apps.core.services import approvals
    pr.submit_price_list(actor=boss, price_list=rev)
    approvals.decide(actor=manager, request_id=ApprovalRequest.objects.unscoped().get(doc_type="price_list", doc_id=str(rev.pk)).pk, decision="approve")
    rev.refresh_from_db()
    pr.publish_price_list(actor=boss, price_list=rev)
    assert price(company, v1, packaging_id=dozen.pk).unit_price == D(1600)
    assert price(company, v1, packaging_id=pack12.pk).unit_price == D(1750)  # untouched
    assert price(company, v1).unit_price == D(150)


def test_markup_and_margin_on_a_pack_use_cost_times_factor(boss, manager, company, levels, v1, stocked, dozen):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "markup", D(20), packaging_id=dozen.pk)])
    r = price(company, v1, packaging_id=dozen.pk)
    assert r.cost == D(1200) and r.unit_price == D(1440) and r.method == "markup"  # 100 x 12 x 1.2
    assert r.markup_pct == D(20) and not r.below_cost


def test_a_pack_with_no_price_of_its_own_is_derived_from_the_piece_price_and_says_so(boss, manager, company, levels, v1, stocked, dozen):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150))])
    r = price(company, v1, packaging_id=dozen.pk)
    assert r.unit_price == D(1800) and r.derived and r.packaging_id == dozen.pk  # 12 x 150


def test_quantity_tiers_for_a_pack_count_packs_not_pieces(boss, manager, company, levels, v1, stocked, dozen):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(1700), packaging_id=dozen.pk),
                                                    ItemIn(v1.pk, "fixed", D(1600), min_quantity=D(3), packaging_id=dozen.pk)])
    assert price(company, v1, packaging_id=dozen.pk, quantity=2).unit_price == D(1700)
    assert price(company, v1, packaging_id=dozen.pk, quantity=3).unit_price == D(1600)  # three dozen, not 36 pieces


def test_a_pack_price_below_the_cost_of_the_pack_is_flagged(boss, manager, company, levels, v1, stocked, dozen):
    pl = live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(1100), packaging_id=dozen.pk)])
    r = price(company, v1, packaging_id=dozen.pk)
    assert r.below_cost and r.cost == D(1200)
    h = PriceHistory.objects.unscoped().get(price_list=pl)
    assert h.packaging_id == dozen.pk and h.below_cost and h.cost == D(1200)
    assert sel.below_cost_items(pl)[0]["packaging_id"] == dozen.pk


def test_the_same_tier_may_be_priced_for_the_piece_and_for_a_pack_but_not_twice(boss, company, levels, v1, dozen):
    ok = [ItemIn(v1.pk, "fixed", D(150)), ItemIn(v1.pk, "fixed", D(1700), packaging_id=dozen.pk)]
    pr.create_price_list(actor=boss, company=company, name="A", level=levels["retail"], start_date=TODAY, items=ok)
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="B", level=levels["retail"], start_date=TODAY,
                             items=ok + [ItemIn(v1.pk, "fixed", D(1), packaging_id=dozen.pk)])
    assert e.value.code == "duplicate_item"


def test_a_price_for_a_pack_of_another_product_or_a_switched_off_pack_is_refused(boss, company, levels, v1, v2, dozen):
    other = pk.create_packaging(actor=boss, variant=v2, name="Box", code="BOX", factor=6)
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="A", level=levels["retail"], start_date=TODAY,
                             items=[ItemIn(v1.pk, "fixed", D(1), packaging_id=other.pk)])
    assert e.value.code == "unknown_packaging"
    pk.set_active(actor=boss, packaging=dozen, active=False)
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="B", level=levels["retail"], start_date=TODAY,
                             items=[ItemIn(v1.pk, "fixed", D(1), packaging_id=dozen.pk)])
    assert e.value.code == "packaging_inactive"


def test_resolving_for_a_pack_that_does_not_belong_to_the_variant_is_refused(boss, manager, company, levels, v1, v2, stocked, dozen):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150)), ItemIn(v2.pk, "fixed", D(10))])
    with pytest.raises(ValidationFailure) as e:
        price(company, v2, packaging_id=dozen.pk)
    assert e.value.code == "unknown_packaging"


def test_pricing_the_pieces_is_unchanged_by_packaging_existing(boss, manager, company, levels, v1, stocked, dozen):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "markup", D(50))])
    r = price(company, v1)
    assert r.unit_price == D(150) and r.cost == D(100) and r.packaging_id is None
