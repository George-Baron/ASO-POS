"""Stock ledger (doc 16 step 3): append-only moves, quants as a projection, FIFO cost layers, idempotent posting."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, connection

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent
from apps.inventory.models import LedgerImmutable, StockLayer, StockMove, StockMoveLine, StockQuant
from apps.inventory.services import ledger
from apps.inventory.services.ledger import Line
from apps.inventory.tests.conftest import issue, receive

pytestmark = pytest.mark.django_db
D = Decimal


def qty(loc, variant, batch=None):
    q = StockQuant.objects.unscoped().filter(location=loc, variant=variant, batch_id=batch).first()
    return q.quantity if q else D(0)


def layers(branch, variant):
    return list(StockLayer.objects.unscoped().filter(branch=branch, variant=variant).order_by("received_at", "id"))


# --- receipts, issues, FIFO ---------------------------------------------------------------------------------
def test_receipt_updates_quant_creates_a_cost_layer_numbers_and_audits(move, v1, loc_a1, branch_a):
    m = receive(move, v1, loc_a1, 10, "100")
    assert qty(loc_a1, v1) == 10
    (ly,) = layers(branch_a, v1)
    assert (ly.quantity_in, ly.remaining, ly.unit_cost) == (10, 10, 100)
    line = m.lines.unscoped().get()
    assert line.cost_amount == D("1000.0000") and m.reference
    assert AuditEvent.objects.unscoped().filter(action="inventory.move.posted", object_id=str(m.pk)).count() == 1


def test_issue_consumes_oldest_layers_first(move, v1, loc_a1, branch_a):
    receive(move, v1, loc_a1, 10, "100")
    receive(move, v1, loc_a1, 10, "120")
    m = issue(move, v1, loc_a1, 15)
    line = m.lines.unscoped().get()
    assert line.cost_amount == D("1600.0000") and line.unit_cost == D("106.6667") and not line.cost_estimated
    assert [(ly.remaining) for ly in layers(branch_a, v1)] == [0, 5]
    assert qty(loc_a1, v1) == 5
    assert ledger.stock_value(branch_a.pk, v1.pk) == D("600.0000")


def test_cannot_issue_more_than_is_there_and_nothing_changes(move, v1, loc_a1, branch_a):
    receive(move, v1, loc_a1, 5, "10")
    with pytest.raises(Conflict) as exc:
        issue(move, v1, loc_a1, 6)
    assert exc.value.code == "insufficient_stock"
    assert qty(loc_a1, v1) == 5 and StockMove.objects.unscoped().count() == 1
    assert [ly.remaining for ly in layers(branch_a, v1)] == [5]


def test_products_flagged_for_negative_stock_may_go_below_zero_with_an_estimated_cost(move, vneg, loc_a1, branch_a):
    receive(move, vneg, loc_a1, 2, "50")
    m = issue(move, vneg, loc_a1, 5)
    line = m.lines.unscoped().get()
    assert qty(loc_a1, vneg) == -3
    assert line.cost_estimated and line.cost_amount == D("250.0000")  # 2 at 50 real + 3 at the last known 50
    # the next receipt first settles the debt, so stock value tracks the quantity
    receive(move, vneg, loc_a1, 10, "60")
    assert qty(loc_a1, vneg) == 7
    assert sum(ly.remaining for ly in layers(branch_a, vneg)) == 7


def test_negative_stock_with_no_cost_history_is_costed_at_zero_and_flagged(move, vneg, loc_a1):
    line = issue(move, vneg, loc_a1, 1).lines.unscoped().get()
    assert line.cost_estimated and line.cost_amount == D("0.0000")


# --- transfers ----------------------------------------------------------------------------------------------
def test_transfer_within_a_branch_moves_quantity_but_not_cost_layers(move, v1, loc_a1, loc_a2, branch_a):
    receive(move, v1, loc_a1, 10, "100")
    before = [(ly.pk, ly.remaining) for ly in layers(branch_a, v1)]
    move([Line(variant_id=v1.pk, quantity=D(4), from_location_id=loc_a1.pk, to_location_id=loc_a2.pk)], move_type="transfer")
    assert (qty(loc_a1, v1), qty(loc_a2, v1)) == (6, 4)
    assert [(ly.pk, ly.remaining) for ly in layers(branch_a, v1)] == before


def test_transfer_between_branches_carries_cost_to_the_receiving_branch(move, v1, loc_a1, loc_b1, branch_a, branch_b):
    receive(move, v1, loc_a1, 10, "100")
    receive(move, v1, loc_a1, 10, "120")
    move([Line(variant_id=v1.pk, quantity=D(15), from_location_id=loc_a1.pk, to_location_id=loc_b1.pk)], move_type="transfer")
    assert qty(loc_b1, v1) == 15 and qty(loc_a1, v1) == 5
    assert sorted((ly.unit_cost, ly.remaining) for ly in layers(branch_b, v1)) == [(100, 10), (120, 5)]
    assert ledger.stock_value(branch_a.pk, v1.pk) == D("600.0000")
    assert ledger.stock_value(branch_b.pk, v1.pk) == D("1600.0000")


# --- batches ------------------------------------------------------------------------------------------------
def test_batch_tracked_products_need_a_batch_and_others_must_not_have_one(move, boss, v1, vbatch, loc_a1):
    from apps.catalog.services import catalogue as cat

    with pytest.raises(ValidationFailure) as exc:
        receive(move, vbatch, loc_a1, 1, "5")
    assert exc.value.code == "batch_required"
    b = cat.create_batch(actor=boss, variant=vbatch, batch_number="L1")
    with pytest.raises(ValidationFailure) as exc:
        receive(move, v1, loc_a1, 1, "5", batch_id=b.pk)
    assert exc.value.code == "batch_not_allowed"
    other = cat.create_product(actor=boss, company=vbatch.company, name="O", unit=vbatch.product.unit, sku="OB", track_batches=True)
    ob = cat.create_batch(actor=boss, variant=other.default_variant(), batch_number="L1")
    with pytest.raises(ValidationFailure) as exc:
        receive(move, vbatch, loc_a1, 1, "5", batch_id=ob.pk)
    assert exc.value.code == "batch_mismatch"


def test_quantities_are_kept_per_batch(move, boss, vbatch, loc_a1):
    from apps.catalog.services import catalogue as cat

    b1 = cat.create_batch(actor=boss, variant=vbatch, batch_number="L1")
    b2 = cat.create_batch(actor=boss, variant=vbatch, batch_number="L2")
    receive(move, vbatch, loc_a1, 5, "10", batch_id=b1.pk)
    receive(move, vbatch, loc_a1, 7, "10", batch_id=b2.pk)
    assert (qty(loc_a1, vbatch, b1.pk), qty(loc_a1, vbatch, b2.pk)) == (5, 7)
    with pytest.raises(Conflict):
        issue(move, vbatch, loc_a1, 6, batch_id=b1.pk)  # only 5 of L1, even though 12 in total


# --- shape and scope validation -----------------------------------------------------------------------------
@pytest.mark.parametrize("kwargs,code", [
    ({"quantity": D(0), "to_location_id": "a1", "unit_cost": D(1)}, "bad_quantity"),
    ({"quantity": D(-1), "to_location_id": "a1", "unit_cost": D(1)}, "bad_quantity"),
    ({"quantity": D(1), "from_location_id": "a1", "to_location_id": "a1"}, "same_location"),
    ({"quantity": D(1), "to_location_id": "a1"}, "unit_cost_required"),
    ({"quantity": D(1), "to_location_id": "a1", "unit_cost": D(-1)}, "bad_unit_cost"),
    ({"quantity": D(1)}, "no_location"),
])
def test_bad_lines_are_refused(move, v1, loc_a1, kwargs, code):
    kw = {k: (loc_a1.pk if v == "a1" else v) for k, v in kwargs.items()}
    with pytest.raises(ValidationFailure) as exc:
        move([Line(variant_id=v1.pk, **kw)], move_type="adjustment")
    assert exc.value.code == code


def test_move_type_decides_which_legs_are_allowed(move, v1, loc_a1, loc_a2):
    receive(move, v1, loc_a1, 5, "1")
    with pytest.raises(ValidationFailure):
        move([Line(variant_id=v1.pk, quantity=D(1), from_location_id=loc_a1.pk)], move_type="receipt")
    with pytest.raises(ValidationFailure):
        move([Line(variant_id=v1.pk, quantity=D(1), to_location_id=loc_a1.pk, unit_cost=D(1))], move_type="issue")
    with pytest.raises(ValidationFailure):
        move([Line(variant_id=v1.pk, quantity=D(1), to_location_id=loc_a1.pk, unit_cost=D(1))], move_type="transfer")


def test_empty_blank_and_unknown_requests_are_refused(move, v1, loc_a1):
    with pytest.raises(ValidationFailure):
        move([], move_type="receipt")
    with pytest.raises(ValidationFailure):
        move([Line(variant_id=v1.pk, quantity=D(1), to_location_id=loc_a1.pk, unit_cost=D(1))], source_type=" ")
    with pytest.raises(ValidationFailure):
        move([Line(variant_id=v1.pk, quantity=D(1), to_location_id=loc_a1.pk, unit_cost=D(1))], move_type="teleport")


def test_locations_must_be_active_in_the_same_company_and_branch(move, v1, loc_a1, loc_b1, other_company, branch_a):
    from apps.core.models import Branch, StockLocation, Warehouse

    loc_a1.is_active = False
    loc_a1.save()
    with pytest.raises(ValidationFailure) as exc:
        receive(move, v1, loc_a1, 1, "1")
    assert exc.value.code == "location_inactive"
    with pytest.raises(ValidationFailure) as exc:  # a receipt for branch A cannot land in branch B's location
        receive(move, v1, loc_b1, 1, "1")
    assert exc.value.code == "location_branch_mismatch"
    ob = Branch.objects.unscoped().create(company=other_company, code="X", name="X")
    ow = Warehouse.objects.unscoped().create(company=other_company, branch=ob, code="W", name="W")
    foreign = StockLocation.objects.unscoped().create(company=other_company, branch=ob, warehouse=ow, code="F", name="F")
    with pytest.raises(ValidationFailure) as exc:
        receive(move, v1, foreign, 1, "1")
    assert exc.value.code == "location_company_mismatch"


def test_services_cannot_be_stocked(move, boss, company, unit, loc_a1):
    from apps.catalog.services import catalogue as cat

    svc = cat.create_product(actor=boss, company=company, name="Delivery", unit=unit, sku="DEL", kind="service").default_variant()
    with pytest.raises(ValidationFailure) as exc:
        receive(move, svc, loc_a1, 1, "1")
    assert exc.value.code == "not_stockable"


# --- idempotency --------------------------------------------------------------------------------------------
def test_replaying_the_same_document_ten_times_posts_once(move, v1, loc_a1, branch_a):
    receive(move, v1, loc_a1, 10, "100")
    results = [issue(move, v1, loc_a1, 3, source_type="sale", source_id="S-1") for _ in range(10)]
    assert len({m.pk for m in results}) == 1
    assert qty(loc_a1, v1) == 7
    assert StockMove.objects.unscoped().filter(source_type="sale", source_id="S-1").count() == 1
    assert StockMoveLine.objects.unscoped().filter(move=results[0]).count() == 1
    assert AuditEvent.objects.unscoped().filter(action="inventory.move.posted", object_id=str(results[0].pk)).count() == 1
    assert [ly.remaining for ly in layers(branch_a, v1)] == [7]


def test_same_key_with_a_different_payload_is_refused(move, v1, loc_a1):
    receive(move, v1, loc_a1, 10, "100")
    issue(move, v1, loc_a1, 3, source_type="sale", source_id="S-2")
    with pytest.raises(Conflict) as exc:
        issue(move, v1, loc_a1, 4, source_type="sale", source_id="S-2")
    assert exc.value.code == "idempotency_mismatch"
    assert qty(loc_a1, v1) == 7


# --- the ledger is append-only ------------------------------------------------------------------------------
def test_ledger_rows_cannot_be_changed_or_deleted_through_the_orm(move, v1, loc_a1):
    m = receive(move, v1, loc_a1, 1, "1")
    m.memo = "edited"
    with pytest.raises(LedgerImmutable):
        m.save()
    with pytest.raises(LedgerImmutable):
        m.delete()
    line = m.lines.unscoped().get()
    with pytest.raises(LedgerImmutable):
        line.save()
    with pytest.raises(LedgerImmutable):
        StockMoveLine.objects.unscoped().update(quantity=99)
    with pytest.raises(LedgerImmutable):
        StockMove.objects.unscoped().all().delete()


@pytest.mark.parametrize("table", ["inventory_stockmove", "inventory_stockmoveline", "inventory_stocklayerconsumption"])
def test_database_rejects_updates_and_deletes_on_ledger_tables(move, v1, loc_a1, table):
    receive(move, v1, loc_a1, 3, "1")
    issue(move, v1, loc_a1, 1)
    with pytest.raises(DatabaseError), connection.cursor() as c:
        c.execute(f"UPDATE {table} SET id = id")
    with pytest.raises(DatabaseError), connection.cursor() as c:
        c.execute(f"DELETE FROM {table}")


# --- reversal -----------------------------------------------------------------------------------------------
def test_reversing_an_issue_restores_stock_and_the_exact_layers(move, boss, v1, loc_a1, branch_a):
    receive(move, v1, loc_a1, 10, "100")
    receive(move, v1, loc_a1, 10, "120")
    m = issue(move, v1, loc_a1, 15)
    r = ledger.reverse_move(actor=boss, move=m, reason="customer returned all")
    assert r.reverses_id == m.pk and r.move_type == "reversal"
    assert qty(loc_a1, v1) == 20
    assert [ly.remaining for ly in layers(branch_a, v1)] == [10, 10]
    assert ledger.stock_value(branch_a.pk, v1.pk) == D("2200.0000")


def test_reversing_a_receipt_removes_it_unless_the_stock_was_already_used(move, boss, v1, loc_a1, branch_a):
    r1 = receive(move, v1, loc_a1, 10, "100")
    ledger.reverse_move(actor=boss, move=r1, reason="entered twice")
    assert qty(loc_a1, v1) == 0 and layers(branch_a, v1)[0].remaining == 0
    r2 = receive(move, v1, loc_a1, 10, "100")
    issue(move, v1, loc_a1, 4)
    with pytest.raises(Conflict) as exc:
        ledger.reverse_move(actor=boss, move=r2, reason="oops")
    assert exc.value.code == "stock_already_used"
    assert qty(loc_a1, v1) == 6


def test_a_move_can_be_reversed_once_and_a_reversal_cannot_be_reversed(move, boss, v1, loc_a1):
    m = receive(move, v1, loc_a1, 5, "10")
    rev = ledger.reverse_move(actor=boss, move=m, reason="x")
    with pytest.raises(Conflict) as exc:
        ledger.reverse_move(actor=boss, move=m, reason="again")
    assert exc.value.code == "already_reversed"
    with pytest.raises(Conflict) as exc:
        ledger.reverse_move(actor=boss, move=rev, reason="undo the undo")
    assert exc.value.code == "cannot_reverse_reversal"


def test_reversing_a_cross_branch_transfer_returns_stock_and_cost(move, boss, v1, loc_a1, loc_b1, branch_a, branch_b):
    receive(move, v1, loc_a1, 10, "100")
    t = move([Line(variant_id=v1.pk, quantity=D(6), from_location_id=loc_a1.pk, to_location_id=loc_b1.pk)], move_type="transfer")
    ledger.reverse_move(actor=boss, move=t, reason="wrong branch")
    assert (qty(loc_a1, v1), qty(loc_b1, v1)) == (10, 0)
    assert ledger.stock_value(branch_a.pk, v1.pk) == D("1000.0000") and ledger.stock_value(branch_b.pk, v1.pk) == 0


def test_reversal_is_refused_for_moves_with_estimated_costs(move, boss, vneg, loc_a1):
    m = issue(move, vneg, loc_a1, 2)
    with pytest.raises(Conflict) as exc:
        ledger.reverse_move(actor=boss, move=m, reason="x")
    assert exc.value.code == "reversal_unsupported"


# --- permissions --------------------------------------------------------------------------------------------
def test_posting_needs_the_stock_permission_in_the_branch(move, v1, loc_a1, loc_b1, branch_a, branch_b, make_user, roles, grant, company):
    clerk = grant(make_user("c@x.com"), roles["stock_poster"], company, branch_a).user
    receive(move, v1, loc_a1, 1, "1", actor=clerk)  # allowed in their own branch
    with pytest.raises(PermissionFailure):
        receive(move, v1, loc_b1, 1, "1", actor=clerk, branch=branch_b)
    nobody = make_user("n@x.com")
    with pytest.raises(PermissionFailure):
        receive(move, v1, loc_a1, 1, "1", actor=nobody)


# --- verification of the projection --------------------------------------------------------------------------
def test_verifier_is_clean_normally_and_reports_tampering(move, v1, loc_a1, company, branch_a):
    receive(move, v1, loc_a1, 10, "100")
    issue(move, v1, loc_a1, 3)
    assert ledger.verify_projection(company.pk) == []
    StockQuant.objects.unscoped().filter(location=loc_a1, variant=v1).update(quantity=99)
    drift = ledger.verify_projection(company.pk)
    assert any(d["kind"] == "quant_mismatch" and d["ledger"] == D("7") and d["projection"] == D("99") for d in drift)
    StockQuant.objects.unscoped().filter(location=loc_a1, variant=v1).update(quantity=7)
    StockLayer.objects.unscoped().filter(branch=branch_a, variant=v1).update(remaining=1)
    assert any(d["kind"] == "layer_mismatch" for d in ledger.verify_projection(company.pk))
