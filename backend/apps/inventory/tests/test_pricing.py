"""Pricing core (doc 15, stage 1B): formulas, price lists with approval, history, resolve_price, below-cost flag."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import ApprovalRequest, Role
from apps.core.models.appendonly import LedgerImmutable
from apps.core.services import approvals
from apps.inventory.models import PriceHistory, PriceList
from apps.inventory.pricing import selectors as sel
from apps.inventory.pricing import services as pr
from apps.inventory.pricing.lookup import resolve_price
from apps.inventory.pricing.services import ItemIn
from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db
D = Decimal
TODAY = date.today()


@pytest.fixture
def levels(boss, company):
    pr.create_standard_levels(actor=boss, company=company)
    from apps.inventory.models import PriceLevel
    return {lv.code: lv for lv in PriceLevel.objects.unscoped().filter(company=company)}


@pytest.fixture
def policy(company, boss, roles):
    return approvals.save_policy(
        actor=boss, policy=None, data={"company": company, "doc_type": "price_list", "name": "pl", "min_amount": D(0)},
        steps=[{"order": 1, "name": "Pricing", "approver_role": roles["approver1"]}])


@pytest.fixture
def manager(make_user, roles, grant, company):
    return grant(make_user("pmgr@x.com"), roles["approver1"], company).user


@pytest.fixture
def stock(move, v1, v2, loc_a1):
    receive(move, v1, loc_a1, 10, 100)
    receive(move, v2, loc_a1, 10, 50)


def live(boss, manager, company, level, items=(), name="L", branch=None, priority=0, start=None, end=None, **kw):
    pl = pr.create_price_list(actor=boss, company=company, name=name, level=level, start_date=start or TODAY - timedelta(days=1),
                              end_date=end, branch=branch, priority=priority, items=list(items), **kw)
    pr.submit_price_list(actor=boss, price_list=pl)
    req = ApprovalRequest.objects.unscoped().get(doc_type="price_list", doc_id=str(pl.pk))
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    pl.refresh_from_db()
    return pr.publish_price_list(actor=boss, price_list=pl)


# --- formulas: exact decimals, hold for any cost and margin ----------------------------------------------
@settings(max_examples=200, deadline=None)
@given(cost=st.decimals(min_value="1", max_value="1000000", places=4), pct=st.decimals(min_value="0", max_value="500", places=2))
def test_markup_formula_property(cost, pct):
    p = sel.price_from_formula("markup", pct, cost, D("0.0001"))
    assert p >= cost and abs(sel.markup_pct(p, cost) - pct) <= D("0.01")


@settings(max_examples=200, deadline=None)
@given(cost=st.decimals(min_value="1", max_value="1000000", places=4), pct=st.decimals(min_value="0", max_value="95", places=2))
def test_margin_formula_property(cost, pct):
    p = sel.price_from_formula("margin", pct, cost, D("0.0001"))
    assert p >= cost and abs(sel.margin_pct(p, cost) - pct) <= D("0.01")


def test_known_formula_values_and_rounding_step():
    assert sel.price_from_formula("markup", D(25), D(80)) == D(100)
    assert sel.price_from_formula("margin", D(20), D(80)) == D(100)
    assert sel.price_from_formula("markup", D(10), D("33.33"), D(1)) == D(37)  # 36.663 -> nearest naira
    assert sel.price_from_formula("markup", D(10), D("33.33"), D(5)) == D(35)
    assert sel.price_from_formula("fixed", D("12.5"), None) == D("12.5")
    assert sel.price_from_formula("markup", D(10), None) is None  # needs a cost
    assert sel.margin_pct(D(100), D(80)) == D(20) and sel.markup_pct(D(100), D(80)) == D(25)  # they are different things
    with pytest.raises(ValidationFailure):
        sel.price_from_formula("margin", D(100), D(80))


# --- levels and settings ---------------------------------------------------------------------------------
def test_levels_are_created_explicitly_and_codes_are_unique(boss, company):
    from apps.inventory.models import PriceLevel
    assert PriceLevel.objects.unscoped().count() == 0  # nothing seeded
    assert len(pr.create_standard_levels(actor=boss, company=company)) == 10
    assert pr.create_standard_levels(actor=boss, company=company) == []
    pr.create_level(actor=boss, company=company, code="staff", name="Staff")  # custom level
    with pytest.raises(Conflict) as e:
        pr.create_level(actor=boss, company=company, code="RETAIL", name="again")
    assert e.value.code == "duplicate_code"


def test_costing_method_setting_only_fifo_is_enabled(boss, company):
    assert pr.set_settings(actor=boss, company=company, costing_method="fifo", rounding_step="5").rounding_step == D(5)
    with pytest.raises(Conflict) as e:
        pr.set_settings(actor=boss, company=company, costing_method="average")
    assert e.value.code == "costing_method_not_enabled"
    with pytest.raises(ValidationFailure):
        pr.set_settings(actor=boss, company=company, rounding_step="0")


def test_the_three_costing_methods_compute_cost(boss, company, move, v1, loc_a1, branch_a):
    receive(move, v1, loc_a1, 10, 100)
    receive(move, v1, loc_a1, 10, 200)
    assert sel.current_cost(company.pk, v1.pk, method="fifo") == D(100)
    assert sel.current_cost(company.pk, v1.pk, method="average") == D(150)
    assert sel.current_cost(company.pk, v1.pk, method="standard") is None
    pr.set_standard_cost(actor=boss, company=company, variant_id=v1.pk, cost="120")
    assert sel.current_cost(company.pk, v1.pk, method="standard") == D(120)


# --- lifecycle: nothing is live until approved and published ---------------------------------------------
def test_a_draft_list_prices_nothing(boss, company, levels, v1, stock):
    pr.create_price_list(actor=boss, company=company, name="Retail", level=levels["retail"], start_date=TODAY,
                         items=[ItemIn(v1.pk, "fixed", D(150))])
    with pytest.raises(ValidationFailure) as e:
        resolve_price(company.pk, v1.pk)
    assert e.value.code == "no_price"


def test_submit_needs_a_policy_and_publish_needs_approval(boss, manager, company, levels, v1, stock, policy):
    pl = pr.create_price_list(actor=boss, company=company, name="Retail", level=levels["retail"], start_date=TODAY,
                              items=[ItemIn(v1.pk, "fixed", D(150))])
    with pytest.raises(Conflict) as e:
        pr.publish_price_list(actor=boss, price_list=pl)
    assert e.value.code == "not_approved"
    pr.submit_price_list(actor=boss, price_list=pl)
    pl.refresh_from_db()
    assert pl.status == "pending_approval"
    with pytest.raises(Conflict):
        pr.publish_price_list(actor=boss, price_list=pl)
    with pytest.raises(Conflict) as e:
        pr.replace_items(actor=boss, price_list=pl, items=[])  # frozen once submitted
    assert e.value.code == "not_draft"


def test_submit_without_a_policy_is_blocked(boss, company, levels, v1, stock):
    pl = pr.create_price_list(actor=boss, company=company, name="R", level=levels["retail"], start_date=TODAY,
                              items=[ItemIn(v1.pk, "fixed", D(150))])
    with pytest.raises(Conflict) as e:
        pr.submit_price_list(actor=boss, price_list=pl)
    assert e.value.code == "no_approval_policy"


def test_empty_list_cannot_be_submitted(boss, company, levels):
    pl = pr.create_price_list(actor=boss, company=company, name="Empty", level=levels["retail"], start_date=TODAY)
    with pytest.raises(ValidationFailure) as e:
        pr.submit_price_list(actor=boss, price_list=pl)
    assert e.value.code == "empty_list"


def test_publishing_records_history_that_cannot_be_changed(boss, manager, company, levels, v1, stock, policy):
    pl = live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "markup", D(50))])
    h = PriceHistory.objects.unscoped().get(price_list=pl)
    assert (h.price, h.cost, h.below_cost, h.method) == (D(150), D(100), False, "markup")
    with pytest.raises(LedgerImmutable):
        h.price = D(1)
        h.save()
    with connection.cursor() as c, pytest.raises(Exception, match="append-only"):
        c.execute("DELETE FROM inventory_pricehistory")


def test_revising_a_live_list_replaces_it_only_on_publish(boss, manager, company, levels, v1, stock, policy):
    old = live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150))])
    draft = pr.revise_price_list(actor=boss, price_list=old)
    assert draft.status == "draft" and draft.supersedes_id == old.pk
    pr.replace_items(actor=boss, price_list=draft, items=[ItemIn(v1.pk, "fixed", D(175))])
    assert resolve_price(company.pk, v1.pk).unit_price == D(150)  # the old price stays until the revision is approved
    pr.submit_price_list(actor=boss, price_list=draft)
    approvals.decide(actor=manager, request_id=ApprovalRequest.objects.unscoped().get(doc_id=str(draft.pk), doc_type="price_list").pk,
                     decision="approve")
    draft.refresh_from_db()
    pr.publish_price_list(actor=boss, price_list=draft)
    assert resolve_price(company.pk, v1.pk).unit_price == D(175)
    assert PriceList.objects.unscoped().get(pk=old.pk).is_active is False
    with pytest.raises(Conflict) as e:
        pr.revise_price_list(actor=boss, price_list=old)
    assert e.value.code == "already_revised"


def test_withdrawing_a_live_list(boss, manager, company, levels, v1, stock, policy):
    pl = live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150))])
    pr.deactivate_price_list(actor=boss, price_list=pl, reason="wrong prices")
    with pytest.raises(ValidationFailure):
        resolve_price(company.pk, v1.pk)


# --- resolve_price ---------------------------------------------------------------------------------------
def test_overlapping_lists_resolve_by_priority_and_name_the_winner(boss, manager, company, levels, v1, stock, policy):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150))], name="Standard retail", priority=1)
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(120))], name="Black Friday", priority=5)
    r = resolve_price(company.pk, v1.pk, level_code="retail")
    assert (r.unit_price, r.price_list_name) == (D(120), "Black Friday")
    assert [x["price_list"] for x in r.losers] == ["Standard retail"] and r.losers[0]["reason"] == "lower priority"


def test_equal_priority_prefers_branch_list_then_later_start(boss, manager, company, levels, v1, stock, policy, branch_a):
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150))], name="Company", priority=1)
    live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(140))], name="Branch A", priority=1, branch=branch_a)
    assert resolve_price(company.pk, v1.pk, branch_id=branch_a.pk).price_list_name == "Branch A"
    assert resolve_price(company.pk, v1.pk).price_list_name == "Company"  # no branch given: the branch list is not eligible


def test_dates_levels_and_quantity_tiers(boss, manager, company, levels, v1, stock, policy):
    live(boss, manager, company, levels["retail"],
         [ItemIn(v1.pk, "fixed", D(150)), ItemIn(v1.pk, "fixed", D(130), D(10)), ItemIn(v1.pk, "fixed", D(120), D(50))], name="Retail")
    live(boss, manager, company, levels["wholesale"], [ItemIn(v1.pk, "markup", D(20))], name="Wholesale")
    live(boss, manager, company, levels["promotional"], [ItemIn(v1.pk, "fixed", D(99))], name="Future promo",
         start=TODAY + timedelta(days=5))
    live(boss, manager, company, levels["special"], [ItemIn(v1.pk, "fixed", D(90))], name="Expired",
         start=TODAY - timedelta(days=30), end=TODAY - timedelta(days=1))
    assert resolve_price(company.pk, v1.pk, level_code="retail", quantity=1).unit_price == D(150)
    assert resolve_price(company.pk, v1.pk, level_code="retail", quantity=10).unit_price == D(130)
    assert resolve_price(company.pk, v1.pk, level_code="retail", quantity=75).unit_price == D(120)
    assert resolve_price(company.pk, v1.pk, level_code="wholesale").unit_price == D(120)  # cost 100 + 20%
    with pytest.raises(ValidationFailure):
        resolve_price(company.pk, v1.pk, level_code="promotional")
    with pytest.raises(ValidationFailure):
        resolve_price(company.pk, v1.pk, level_code="special")
    assert resolve_price(company.pk, v1.pk, level_code="promotional", on_date=TODAY + timedelta(days=6)).unit_price == D(99)


def test_default_rule_prices_variants_without_an_item(boss, manager, company, levels, v1, v2, stock, policy):
    live(boss, manager, company, levels["wholesale"], [ItemIn(v1.pk, "fixed", D(111))], name="Wholesale",
         default_method="margin", default_value=D(20))
    assert resolve_price(company.pk, v1.pk).unit_price == D(111)
    assert resolve_price(company.pk, v2.pk).unit_price == D(63)  # 50 / 0.8 = 62.5 -> nearest naira (default step 1)


def test_below_cost_is_flagged_not_hidden(boss, manager, company, levels, v1, stock, policy):
    pl = pr.create_price_list(actor=boss, company=company, name="Oops", level=levels["retail"], start_date=TODAY,
                              items=[ItemIn(v1.pk, "fixed", D(90))])
    assert [x["sku"] for x in sel.below_cost_items(pl)] == [v1.sku]
    pr.submit_price_list(actor=boss, price_list=pl)
    req = ApprovalRequest.objects.unscoped().get(doc_type="price_list", doc_id=str(pl.pk))
    assert "1 priced below cost" in req.summary
    approvals.decide(actor=manager, request_id=req.pk, decision="approve")
    pl.refresh_from_db()
    pr.publish_price_list(actor=boss, price_list=pl)
    r = resolve_price(company.pk, v1.pk)
    assert r.below_cost and r.cost == D(100) and round(r.margin_pct, 2) == D("-11.11") and r.markup_pct == D(-10)
    assert PriceHistory.objects.unscoped().get(price_list=pl).below_cost


def test_a_formula_list_cannot_price_a_variant_with_no_cost(boss, manager, company, levels, v1, policy):
    live(boss, manager, company, levels["wholesale"], [ItemIn(v1.pk, "markup", D(20))], name="W")
    with pytest.raises(ValidationFailure) as e:
        resolve_price(company.pk, v1.pk)  # nothing received yet
    assert e.value.code == "no_price" and e.value.extra["skipped"][0]["price_list"] == "W"


# --- validation and permission ---------------------------------------------------------------------------
@pytest.mark.parametrize("item,code", [
    (("fixed", "-1", "1"), "bad_value"), (("margin", "100", "1"), "bad_margin"), (("bogus", "5", "1"), "bad_method"),
    (("fixed", "5", "0"), "bad_quantity"), (("fixed", "5.00001", "1"), "bad_value"),
])
def test_bad_items_are_refused(boss, company, levels, v1, item, code):
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="x", level=levels["retail"], start_date=TODAY,
                             items=[ItemIn(v1.pk, item[0], D(item[1]), D(item[2]))])
    assert e.value.code == code


def test_duplicate_tier_dates_level_and_variant_checks(boss, company, other_company, levels, v1):
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="x", level=levels["retail"], start_date=TODAY,
                             items=[ItemIn(v1.pk, "fixed", D(1)), ItemIn(v1.pk, "fixed", D(2))])
    assert e.value.code == "duplicate_item"
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="x", level=levels["retail"], start_date=TODAY,
                             end_date=TODAY - timedelta(days=1))
    assert e.value.code == "bad_dates"
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="x", level=levels["retail"], start_date=TODAY,
                             items=[ItemIn(999999, "fixed", D(1))])
    assert e.value.code == "unknown_variant"
    with pytest.raises(ValidationFailure) as e:
        pr.create_price_list(actor=boss, company=company, name="x", level=levels["retail"], start_date=TODAY,
                             default_method="fixed", default_value=D(5))
    assert e.value.code == "bad_method"


def test_permissions_and_branch_scope(boss, manager, make_user, grant, company, levels, v1, stock, policy, branch_a, branch_b):
    nobody = make_user("nobody@x.com")
    with pytest.raises(PermissionFailure):
        pr.create_level(actor=nobody, company=company, code="zz", name="ZZ")
    maker = Role.objects.create(name="PriceMaker", permissions=["inventory.pricing.manage", "inventory.pricing.view"])
    m = grant(make_user("maker@x.com"), maker, company).user
    pl = live(boss, manager, company, levels["retail"], [ItemIn(v1.pk, "fixed", D(150))])
    with pytest.raises(PermissionFailure):
        pr.deactivate_price_list(actor=m, price_list=pl, reason="no")  # publishing rights are separate
    # a branch-A manager cannot touch a branch-B list
    a_mgr = grant(make_user("amgr@x.com"), maker, company, branch_a).user
    b_list = pr.create_price_list(actor=boss, company=company, name="B only", level=levels["retail"], start_date=TODAY, branch=branch_b)
    with pytest.raises(PermissionFailure):
        pr.replace_items(actor=a_mgr, price_list=b_list, items=[])


def test_pricing_api_flow(boss, manager, company, levels, v1, stock, policy):
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_authenticate(boss)
    body = {"company": company.pk, "level": levels["retail"].pk, "name": "Retail", "start_date": str(TODAY),
            "items": [{"variant": v1.pk, "method": "markup", "value": "50"}]}
    r = c.post("/api/v1/pricing/lists/", body, format="json")
    assert r.status_code == 201, r.content
    pk = r.json()["id"]
    assert c.post(f"/api/v1/pricing/lists/{pk}/publish/").status_code == 409  # not approved
    assert c.post(f"/api/v1/pricing/lists/{pk}/submit/").json()["status"] == "pending_approval"
    approvals.decide(actor=manager, request_id=ApprovalRequest.objects.unscoped().get(doc_type="price_list", doc_id=str(pk)).pk,
                     decision="approve")
    assert c.post(f"/api/v1/pricing/lists/{pk}/publish/").json()["status"] == "completed"
    q = c.get(f"/api/v1/pricing/resolve/?company={company.pk}&variant={v1.pk}&quantity=2&level=retail").json()
    assert q["unit_price"] == "150.0000" and q["price_list_name"] == "Retail" and q["below_cost"] is False
    assert c.get(f"/api/v1/pricing/history/?variant={v1.pk}").json()["results"][0]["price"] == "150.0000"
    assert c.put("/api/v1/pricing/settings/", {"company": company.pk, "costing_method": "average"}, format="json").status_code == 409
    assert c.put("/api/v1/pricing/settings/", {"company": company.pk, "rounding_step": "5"}, format="json").status_code == 200
    assert c.get(f"/api/v1/pricing/settings/?company={company.pk}").json()["rounding_step"] == "5.0000"
    assert c.post(f"/api/v1/pricing/levels/standard/?company={company.pk}").status_code == 201
