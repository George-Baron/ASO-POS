"""Manufacturing: recipes, production orders, materials into work in progress, finished goods at cost, reversals."""

from decimal import Decimal

import pytest

from apps.accounting.models import JournalLine
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.inventory.models import StockLayer, StockQuant
from apps.inventory.services import ledger
from apps.manufacturing.models import ProductionOrderComponent
from apps.manufacturing.services import boms, production
from apps.manufacturing.tests.conftest import *  # noqa: F401,F403
from apps.manufacturing.tests.conftest import DAY

pytestmark = pytest.mark.django_db
D = Decimal


def on_hand(v, loc):
    q = StockQuant.objects.unscoped().filter(variant=v, location=loc).first()
    return q.quantity if q else D(0)


def gl(code):
    return sum((ln.debit - ln.credit for ln in JournalLine.objects.unscoped().filter(account__code=code)), D(0))


def iss(boss, order, lines, key="i1"):
    return production.issue_materials(actor=boss, order=order, client_key=key, lines=[production.IssueIn(v.pk, q) for v, q in lines], entry_date=DAY)


# --- recipes -------------------------------------------------------------------------------------------------
def test_a_recipe_needs_materials_and_cannot_contain_its_own_product(company, boss, finished, v1):
    with pytest.raises(ValidationFailure) as e:
        boms.create_bom(actor=boss, company=company, code="x", name="x", output_variant_id=finished.pk, output_quantity="1", components=[])
    assert e.value.code == "no_components"
    with pytest.raises(ValidationFailure) as e:
        boms.create_bom(actor=boss, company=company, code="x", name="x", output_variant_id=finished.pk, output_quantity="1", components=[boms.ComponentIn(finished.pk, "1")])
    assert e.value.code == "self_component"


def test_recipe_codes_are_unique_and_scrap_is_bounded(company, boss, bom, finished, v1):
    with pytest.raises(Conflict) as e:
        boms.create_bom(actor=boss, company=company, code="REC1", name="dup", output_variant_id=finished.pk, output_quantity="1", components=[boms.ComponentIn(v1.pk, "1")])
    assert e.value.code == "duplicate_code"
    with pytest.raises(ValidationFailure) as e:
        boms.create_bom(actor=boss, company=company, code="r2", name="r", output_variant_id=finished.pk, output_quantity="1", components=[boms.ComponentIn(v1.pk, "1", "100")])
    assert e.value.code == "bad_scrap"


def test_editing_a_recipe_does_not_change_an_order_already_made(company, boss, bom, order, v1):
    boms.update_bom(actor=boss, bom=bom, components=[boms.ComponentIn(v1.pk, "99")])
    c = ProductionOrderComponent.objects.unscoped().get(order=order, variant=v1)
    assert c.planned_quantity == D(40)  # 20 per run x 2 runs


# --- orders --------------------------------------------------------------------------------------------------
def test_an_order_works_out_what_it_needs_from_the_recipe_with_scrap(order, v1, v2):
    need = {c.variant_id: c.planned_quantity for c in ProductionOrderComponent.objects.unscoped().filter(order=order)}
    assert need == {v1.pk: D(40), v2.pk: D("11.0000")} and order.reference.startswith("MO/") and order.status == "released"


def test_creating_an_order_is_idempotent_and_a_reused_key_with_other_content_conflicts(boss, company, branch_a, bom, loc_a1, loc_a2, mfg_accounts):
    kw = dict(actor=boss, company=company, branch=branch_a, bom=bom, source_location=loc_a1, output_location=loc_a2, client_key="k")
    a, c1 = production.create_order(planned_quantity="10", **kw)
    b, c2 = production.create_order(planned_quantity="10", **kw)
    assert (c1, c2, a.pk == b.pk) == (True, False, True)
    with pytest.raises(Conflict) as e:
        production.create_order(planned_quantity="11", **kw)
    assert e.value.code == "key_reused"


def test_materials_leave_stock_at_fifo_cost_and_sit_in_work_in_progress(boss, order, v1, v2, loc_a1):
    issue, created = iss(boss, order, [(v1, "20"), (v2, "5")])
    # 10 x 4 + 10 x 5 = 90 for v1; 5 x 8 = 40 for v2
    assert created and issue.cost == D(130)
    order.refresh_from_db()
    assert order.status == "in_progress" and order.materials_cost == D(130)
    assert (on_hand(v1, loc_a1), on_hand(v2, loc_a1)) == (D(80), D(45))
    assert gl("1100") == D(130) and gl("1200") == D(-130)  # in WIP, out of inventory
    assert ledger.verify_projection() == []


def test_issuing_twice_with_the_same_key_moves_nothing_more(boss, order, v1, loc_a1):
    iss(boss, order, [(v1, "10")])
    again, created = iss(boss, order, [(v1, "10")])
    assert created is False and on_hand(v1, loc_a1) == D(90)
    with pytest.raises(Conflict) as e:
        iss(boss, order, [(v1, "11")])
    assert e.value.code == "key_reused"


def test_you_cannot_issue_more_than_the_order_needs_or_something_not_in_the_recipe(boss, order, v1, finished):
    with pytest.raises(ValidationFailure) as e:
        iss(boss, order, [(v1, "41")])
    assert e.value.code == "over_issue"
    with pytest.raises(ValidationFailure) as e:
        iss(boss, order, [(finished, "1")], key="i2")
    assert e.value.code == "not_a_component"


def test_a_draft_order_cannot_take_materials_until_released(boss, company, branch_a, bom, loc_a1, loc_a2, mfg_accounts, stocked, v1):
    o, _ = production.create_order(actor=boss, company=company, branch=branch_a, bom=bom, planned_quantity="10", source_location=loc_a1, output_location=loc_a2, client_key="d")
    with pytest.raises(Conflict) as e:
        iss(boss, o, [(v1, "5")])
    assert e.value.code == "not_open"


def test_completing_receives_finished_goods_at_the_cost_of_everything_put_in_and_clears_work_in_progress(boss, order, v1, v2, finished, loc_a2):
    iss(boss, order, [(v1, "40"), (v2, "10")], key="all")  # 10x4 + 30x5 = 190 ; 10 x 8 = 80 -> 270
    r = production.complete_order(actor=boss, order=order, good_quantity="20", conversion_cost="30", entry_date=DAY)
    assert r.unit_cost == D("15.0000")  # (270 + 30) / 20
    order.refresh_from_db()
    assert order.status == "completed" and order.good_quantity == D(20) and order.conversion_cost == D(30)
    assert on_hand(finished, loc_a2) == D(20)
    assert {x.unit_cost for x in StockLayer.objects.unscoped().filter(variant=finished)} == {D("15.0000")}
    assert gl("1100") == D(0)  # work in progress is empty again
    assert gl("5100") == D(-30)  # labour and overhead added, credited to the conversion account
    assert gl("1200") == D(30)  # the seeded stock has no journal: only -270 materials out and +300 finished goods in show
    assert ledger.stock_value(order.branch_id, finished.pk) == D(300)
    assert ledger.verify_projection() == []


def test_the_cost_of_rejected_units_stays_in_the_good_units(boss, order, v1, v2, finished):
    iss(boss, order, [(v1, "40"), (v2, "10")], key="all")
    r = production.complete_order(actor=boss, order=order, good_quantity="15", rejected_quantity="5", entry_date=DAY)
    assert r.unit_cost == D("18.0000") and r.rejected_quantity == D(5)  # 270 / 15


def test_unit_cost_rounding_never_unbalances_the_books(boss, order, v1, v2, finished):
    iss(boss, order, [(v1, "10")], key="a")  # 10 x 4 = 40
    production.complete_order(actor=boss, order=order, good_quantity="3", entry_date=DAY)  # 40 / 3 = 13.3333
    assert gl("1100") == D(0)
    assert sum((ln.debit - ln.credit for ln in JournalLine.objects.unscoped().all()), D(0)) == D(0)


def test_cannot_complete_more_than_planned_or_with_nothing_put_in(boss, order, v1):
    with pytest.raises(Conflict) as e:
        production.complete_order(actor=boss, order=order, good_quantity="1", entry_date=DAY)
    assert e.value.code == "not_in_progress"
    iss(boss, order, [(v1, "10")])
    with pytest.raises(ValidationFailure) as e:
        production.complete_order(actor=boss, order=order, good_quantity="21", entry_date=DAY)
    assert e.value.code == "over_production"


def test_a_recipe_that_needs_a_quality_check_blocks_completion_until_one_passes(boss, company, bom, order, v1):
    boms.update_bom(actor=boss, bom=bom, requires_quality_check=True)
    iss(boss, order, [(v1, "10")])
    with pytest.raises(Conflict) as e:
        production.complete_order(actor=boss, order=order, good_quantity="5", entry_date=DAY)
    assert e.value.code == "quality_check_required"
    production.record_quality_check(actor=boss, order=order, checked_quantity="5", rejected_quantity="5", passed=False, notes="cracked")
    with pytest.raises(Conflict):
        production.complete_order(actor=boss, order=order, good_quantity="5", entry_date=DAY)
    production.record_quality_check(actor=boss, order=order, checked_quantity="5", passed=True)
    assert production.complete_order(actor=boss, order=order, good_quantity="5", entry_date=DAY).good_quantity == D(5)


def test_a_check_cannot_reject_more_than_it_checked(boss, order, v1):
    iss(boss, order, [(v1, "10")])
    with pytest.raises(ValidationFailure) as e:
        production.record_quality_check(actor=boss, order=order, checked_quantity="2", rejected_quantity="3", passed=False)
    assert e.value.code == "bad_quantity"


# --- reversals ------------------------------------------------------------------------------------------------
def test_reversing_an_issue_puts_the_materials_back_and_empties_work_in_progress(boss, order, v1, loc_a1):
    issue, _ = iss(boss, order, [(v1, "20")])
    production.reverse_issue(actor=boss, issue=issue, reason="wrong batch")
    order.refresh_from_db()
    assert order.status == "released" and order.materials_cost == D(0) and on_hand(v1, loc_a1) == D(100)
    assert gl("1100") == D(0) and gl("1200") == D(0)
    with pytest.raises(Conflict) as e:
        production.reverse_issue(actor=boss, issue=issue, reason="again")
    assert e.value.code == "already_reversed"


def test_an_issue_cannot_be_reversed_after_completion_until_the_completion_is_reversed(boss, order, v1, finished, loc_a2):
    issue, _ = iss(boss, order, [(v1, "10")])
    production.complete_order(actor=boss, order=order, good_quantity="5", entry_date=DAY)
    with pytest.raises(Conflict) as e:
        production.reverse_issue(actor=boss, issue=issue, reason="x")
    assert e.value.code == "order_completed"
    production.reverse_completion(actor=boss, order=order, reason="miscount")
    order.refresh_from_db()
    assert order.status == "in_progress" and on_hand(finished, loc_a2) == D(0) and gl("1100") == D(40)
    production.reverse_issue(actor=boss, issue=issue, reason="x")
    assert gl("1100") == D(0) and gl("1200") == D(0)


def test_a_completion_cannot_be_reversed_once_the_finished_goods_are_sold(boss, order, v1, finished, loc_a2, move):
    iss(boss, order, [(v1, "10")])
    production.complete_order(actor=boss, order=order, good_quantity="5", entry_date=DAY)
    move([ledger.Line(variant_id=finished.pk, quantity=D(5), from_location_id=loc_a2.pk)], move_type="issue")
    with pytest.raises(Conflict) as e:
        production.reverse_completion(actor=boss, order=order, reason="too late")
    assert e.value.code == "stock_already_used"
    order.refresh_from_db()
    assert order.status == "completed"  # nothing was half-undone


def test_an_order_with_issued_materials_cannot_be_cancelled_but_a_released_one_can(boss, order, v1):
    issue, _ = iss(boss, order, [(v1, "10")])
    with pytest.raises(Conflict) as e:
        production.cancel_order(actor=boss, order=order, reason="no")
    assert e.value.code == "has_issues"
    production.reverse_issue(actor=boss, issue=issue, reason="back")
    production.cancel_order(actor=boss, order=order, reason="not needed")
    order.refresh_from_db()
    assert order.status == "cancelled"


def test_cancelling_needs_a_reason(boss, order):
    with pytest.raises(ValidationFailure) as e:
        production.cancel_order(actor=boss, order=order, reason=" ")
    assert e.value.code == "reason_required"


def test_without_the_accounts_set_nothing_is_issued(boss, company, branch_a, bom, loc_a1, loc_a2, stocked, v1):
    o, _ = production.create_order(actor=boss, company=company, branch=branch_a, bom=bom, planned_quantity="10", source_location=loc_a1, output_location=loc_a2, client_key="n")
    production.release_order(actor=boss, order=o)
    with pytest.raises(Conflict) as e:
        iss(boss, o, [(v1, "5")])
    assert e.value.code == "manufacturing_accounts_missing"


def test_a_user_with_no_manufacturing_permission_cannot_issue(make_user, grant, roles, company, order, v1):
    u = make_user("viewer@x.com")
    grant(u, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        production.issue_materials(actor=u, order=order, client_key="z", lines=[production.IssueIn(v1.pk, "1")])


def test_accounts_must_be_different_and_of_the_right_type(company, boss, coa, period):
    from apps.manufacturing.services import setup
    with pytest.raises(ValidationFailure) as e:
        setup.set_accounts(actor=boss, company=company, inventory=coa["1200"], wip=coa["1200"], conversion=coa["5100"])
    assert e.value.code == "accounts_must_differ"
    with pytest.raises(ValidationFailure) as e:
        setup.set_accounts(actor=boss, company=company, inventory=coa["4100"], wip=coa["1100"], conversion=coa["5100"])
    assert e.value.code == "account_type_mismatch"
