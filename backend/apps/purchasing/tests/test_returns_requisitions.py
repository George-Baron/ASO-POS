# ruff: noqa: F811
"""Doc 31: returns to supplier (capped against the original receipt) and requisitions (never a purchase order)."""

from decimal import Decimal

import pytest

from apps.accounting.models import JournalEntry, JournalLine
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.inventory.models import ReorderLevel, StockQuant
from apps.inventory.services import holds
from apps.purchasing.models import PurchaseOrder, Requisition, SupplierReturn
from apps.purchasing.services import requisitions, supplier_returns
from apps.purchasing.services.supplier_returns import ReturnLineIn
from apps.purchasing.tests.conftest import *  # noqa: F401,F403
from apps.purchasing.tests.test_bills import ap, bill, receipt  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal


def back(boss, receipt, qty, key="r1", **kw):
    return supplier_returns.return_to_supplier(actor=boss, company=receipt.company, receipt=receipt, client_key=key, reason="damaged",
                                               lines=[ReturnLineIn(1, D(qty))], **kw)


def on_hand(v, loc):
    q = StockQuant.objects.unscoped().filter(variant=v, location=loc).first()
    return q.quantity if q else D(0)


def test_a_return_takes_stock_out_posts_the_journal_and_expects_a_credit_note(boss, receipt, loc_a1, v1, ap):
    sr = back(boss, receipt, 4)
    assert on_hand(v1, loc_a1) == D(6)
    assert sr.credit_status == "credit_expected" and sr.total_value == D(400)
    je = JournalEntry.objects.unscoped().get(source_type="supplier_return", source_id=str(sr.pk))
    assert {(ln.account.code, ln.debit, ln.credit) for ln in JournalLine.objects.unscoped().filter(entry=je).select_related("account")} == {("2100", D(400), D(0)), ("1200", D(0), D(400))}
    assert receipt.purchase_order.lines.unscoped().get(variant=v1).received_quantity == D(6)


def test_the_return_is_capped_at_what_was_received_minus_what_already_went_back(boss, receipt, loc_a1, v1):
    back(boss, receipt, 7, key="a")
    with pytest.raises(Conflict) as e:
        back(boss, receipt, 4, key="b")
    assert e.value.code == "return_exceeds_receipt"
    back(boss, receipt, 3, key="c")
    assert on_hand(v1, loc_a1) == D(0)
    assert SupplierReturn.objects.unscoped().count() == 2


def test_a_retry_posts_once_and_a_different_body_is_refused(boss, receipt, loc_a1, v1):
    a = back(boss, receipt, 2)
    assert back(boss, receipt, 2).pk == a.pk and on_hand(v1, loc_a1) == D(8)
    with pytest.raises(Conflict) as e:
        back(boss, receipt, 3)
    assert e.value.code == "idempotency_mismatch"


def test_billed_goods_are_refused_until_a_credit_note_route_exists(boss, receipt, ap, coa):
    bill(boss, receipt)
    with pytest.raises(Conflict) as e:
        back(boss, receipt, 1)
    assert e.value.code == "receipt_billed"


def test_reason_lines_permission_are_checked(boss, receipt, make_user):
    with pytest.raises(ValidationFailure):
        supplier_returns.return_to_supplier(actor=boss, company=receipt.company, receipt=receipt, client_key="x", reason=" ", lines=[ReturnLineIn(1, D(1))])
    with pytest.raises(ValidationFailure):
        supplier_returns.return_to_supplier(actor=boss, company=receipt.company, receipt=receipt, client_key="x", reason="r", lines=[ReturnLineIn(9, D(1))])
    with pytest.raises(PermissionFailure):
        back(make_user("nobody@x.com"), receipt, 1)


def test_quarantined_stock_can_go_back_by_releasing_its_hold_in_the_same_step(boss, receipt, company, branch_a, loc_a1, v1):
    h = holds.place_hold(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, quantity="10", reason_code="quarantine")
    with pytest.raises(Conflict) as e:
        back(boss, receipt, 4, key="blocked")
    assert e.value.code == "stock_not_available"
    back(boss, receipt, 4, key="ok", release_hold_ref=h.hold_ref)
    assert holds.open_quantity(h.hold_ref, company.pk) == D(6)
    assert on_hand(v1, loc_a1) == D(6)


def test_a_requisition_from_suggestions_is_never_a_purchase_order(boss, company, branch_a, v1, loc_a1):
    ReorderLevel.objects.unscoped().create(company=company, branch=branch_a, variant=v1, min_quantity=D(20), lead_time_days=0)
    before = PurchaseOrder.objects.unscoped().count()
    r = requisitions.from_suggestions(actor=boss, company=company, branch=branch_a, client_key="rq1")
    assert r.status == "open" and r.source == "replenishment" and r.lines.unscoped().get().quantity == D(20)
    assert PurchaseOrder.objects.unscoped().count() == before
    # the open requisition counts as incoming, so asking again finds nothing to order
    with pytest.raises(Conflict) as e:
        requisitions.from_suggestions(actor=boss, company=company, branch=branch_a, client_key="rq2")
    assert e.value.code == "nothing_to_order"


def test_requisition_replay_cancel_and_permission(boss, company, branch_a, v1, make_user):
    a = requisitions.create(actor=boss, company=company, branch=branch_a, client_key="k", lines=[(v1.pk, "5"), (v1.pk, "2")])
    assert requisitions.create(actor=boss, company=company, branch=branch_a, client_key="k", lines=[(v1.pk, "5")]).pk == a.pk
    assert a.lines.unscoped().get().quantity == D(7)
    with pytest.raises(ValidationFailure):
        requisitions.cancel(actor=boss, requisition=a, reason=" ")
    assert requisitions.cancel(actor=boss, requisition=a, reason="not needed").status == "cancelled"
    with pytest.raises(Conflict):
        requisitions.cancel(actor=boss, requisition=a, reason="again")
    with pytest.raises(PermissionFailure):
        requisitions.create(actor=make_user("n@x.com"), company=company, branch=branch_a, client_key="z", lines=[(v1.pk, "1")])
    assert Requisition.objects.unscoped().count() == 1
