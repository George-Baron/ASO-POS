"""Receiving stock (stage 1C-lite): suppliers, purchase orders with approval, goods receipts that post stock and a
goods-received-not-invoiced accrual in one transaction."""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.accounting.models import JournalEntry, JournalLine
from apps.catalog.models import Batch
from apps.catalog.services import catalogue as cat
from apps.core.exceptions import Conflict, DomainError, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent, Role
from apps.inventory.models import StockLayer, StockQuant
from apps.inventory.tests.conftest import receive  # noqa: F401
from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine, Supplier
from apps.purchasing.services import orders, receiving, suppliers
from apps.purchasing.tests.conftest import *  # noqa: F401,F403
from apps.purchasing.tests.conftest import ORDER_DATE, RECEIVED_AT, approve_po

pytestmark = pytest.mark.django_db
D = Decimal


def qty(v, loc):
    q = StockQuant.objects.unscoped().filter(variant=v, location=loc).first()
    return q.quantity if q else D(0)


def grn(boss, po, loc, lines, key="k1", **kw):
    return receiving.receive_goods(actor=boss, company=po.company, branch=po.branch, supplier=po.supplier, purchase_order=po, location=loc,
                                   client_key=key, received_at=RECEIVED_AT, lines=lines, **kw)


def RL(v, q, cost=None, **kw):
    return receiving.ReceiptLineIn(v.pk, D(q), None if cost is None else D(cost), **kw)


# --- suppliers ----------------------------------------------------------------------------------------------
def test_suppliers_have_unique_codes_and_need_a_name(company, boss, supplier):
    with pytest.raises(Conflict) as e:
        suppliers.create_supplier(actor=boss, company=company, code="sup1", name="Dup")
    assert e.value.code == "duplicate_code"
    with pytest.raises(ValidationFailure):
        suppliers.create_supplier(actor=boss, company=company, code="S2", name="  ")


def test_only_supplier_managers_create_suppliers(company, make_user):
    with pytest.raises(PermissionFailure):
        suppliers.create_supplier(actor=make_user("n@x.com"), company=company, code="S9", name="X")


def test_an_inactive_supplier_cannot_be_ordered_from(company, branch_a, boss, supplier, v1):
    suppliers.set_active(actor=boss, supplier=supplier, active=False)
    with pytest.raises(ValidationFailure) as e:
        orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(1), D(1))])
    assert e.value.code == "supplier_inactive"


# --- purchase orders ----------------------------------------------------------------------------------------
def test_an_order_is_numbered_valued_and_starts_as_a_draft(company, branch_a, boss, supplier, v1, v2):
    o = orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(10), D(100)), orders.OrderLineIn(v2.pk, D(5), D("40.5"))])
    assert o.status == "draft" and o.reference.startswith("PO") and o.total_value == D("1202.5")


@pytest.mark.parametrize("q,c,code", [("0", "1", "bad_quantity"), ("-1", "1", "bad_quantity"), ("1", "-1", "bad_unit_cost"), ("1.00001", "1", "bad_quantity")])
def test_bad_order_lines_are_refused(company, branch_a, boss, supplier, v1, q, c, code):
    with pytest.raises(ValidationFailure) as e:
        orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(q), D(c))])
    assert e.value.code == code
    assert not PurchaseOrder.objects.unscoped().exists()


def test_an_order_needs_lines_and_a_supplier_from_the_same_company(company, branch_a, boss, supplier, other_company, v1):
    with pytest.raises(ValidationFailure) as e:
        orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE, lines=[])
    assert e.value.code == "no_lines"
    foreign = Supplier.objects.unscoped().create(company=other_company, code="F1", name="Foreign")
    with pytest.raises(ValidationFailure) as e:
        orders.create_order(actor=boss, company=company, branch=branch_a, supplier=foreign, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(1), D(1))])
    assert e.value.code == "company_mismatch"


def test_submitting_fails_closed_without_an_approval_policy(company, branch_a, boss, supplier, v1):
    o = orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(1), D(1))])
    with pytest.raises(Conflict) as e:
        orders.submit_order(actor=boss, order=o)
    assert e.value.code == "no_approval_policy"
    o.refresh_from_db()
    assert o.status == "draft"


def test_an_approved_order_is_open_for_receiving(po):
    assert po.status == "approved"


def test_a_draft_order_cannot_be_received(company, branch_a, boss, supplier, accounts, loc_a1, v1):
    o = orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                            lines=[orders.OrderLineIn(v1.pk, D(1), D(1))])
    with pytest.raises(Conflict) as e:
        grn(boss, o, loc_a1, [RL(v1, 1)])
    assert e.value.code == "po_not_open"
    assert not GoodsReceipt.objects.unscoped().exists()


# --- receiving ----------------------------------------------------------------------------------------------
def test_receiving_puts_stock_in_at_cost_and_accrues_the_liability_in_one_go(po, boss, accounts, loc_a1, v1, v2):
    g = grn(boss, po, loc_a1, [RL(v1, 10), RL(v2, 5)])
    assert (qty(v1, loc_a1), qty(v2, loc_a1)) == (D(10), D(5))
    assert {x.remaining * x.unit_cost for x in StockLayer.objects.unscoped().filter(variant=v1)} == {D(1000)}
    assert g.total_value == D(1200) and g.reference
    je = JournalEntry.objects.unscoped().get(source_type="goods_receipt", source_id=str(g.pk))
    lines = {(ln.account.code, ln.debit, ln.credit) for ln in JournalLine.objects.unscoped().filter(entry=je).select_related("account")}
    assert lines == {("1200", D(1200), D(0)), ("2100", D(0), D(1200))}
    assert AuditEvent.objects.unscoped().filter(action="purchasing.receipt.posted").count() == 1


def test_receipt_cost_defaults_to_the_order_cost_and_may_differ_with_the_variance_kept(po, boss, accounts, loc_a1, v1):
    g = grn(boss, po, loc_a1, [RL(v1, 4, 110)])  # supplier charged more than ordered
    ln = GoodsReceiptLine.objects.unscoped().get(receipt=g)
    assert (ln.unit_cost, ln.ordered_unit_cost) == (D(110), D(100))
    assert g.total_value == D(440)
    g2 = grn(boss, po, loc_a1, [RL(v1, 2)], key="k2")  # no cost given: the order's
    assert GoodsReceiptLine.objects.unscoped().get(receipt=g2).unit_cost == D(100)


def test_partial_receipts_accumulate_and_the_order_shows_what_is_still_due(po, boss, accounts, loc_a1, v1, v2):
    grn(boss, po, loc_a1, [RL(v1, 4)])
    grn(boss, po, loc_a1, [RL(v1, 6), RL(v2, 1)], key="k2")
    due = {ln.variant_id: ln.quantity - ln.received_quantity for ln in PurchaseOrderLine.objects.unscoped().filter(order=po)}
    assert due == {v1.pk: D(0), v2.pk: D(4)}
    assert orders.receipt_state(po) == "partly_received"
    grn(boss, po, loc_a1, [RL(v2, 4)], key="k3")
    assert orders.receipt_state(po) == "fully_received"


def test_you_cannot_receive_more_than_was_ordered_and_nothing_is_written(po, boss, accounts, loc_a1, v1):
    with pytest.raises(ValidationFailure) as e:
        grn(boss, po, loc_a1, [RL(v1, 11)])
    assert e.value.code == "over_receipt"
    assert qty(v1, loc_a1) == 0 and not GoodsReceipt.objects.unscoped().exists() and not JournalEntry.objects.unscoped().exists()
    grn(boss, po, loc_a1, [RL(v1, 7)])
    with pytest.raises(ValidationFailure):
        grn(boss, po, loc_a1, [RL(v1, 4)], key="k2")


def test_a_line_not_on_the_order_is_refused(po, boss, accounts, loc_a1, vneg):
    with pytest.raises(ValidationFailure) as e:
        grn(boss, po, loc_a1, [RL(vneg, 1)])
    assert e.value.code == "not_on_order"


def test_a_replay_with_the_same_key_changes_nothing_and_a_different_body_is_refused(po, boss, accounts, loc_a1, v1):
    a = grn(boss, po, loc_a1, [RL(v1, 3)])
    b = grn(boss, po, loc_a1, [RL(v1, 3)])
    assert a.pk == b.pk and qty(v1, loc_a1) == 3 and GoodsReceipt.objects.unscoped().count() == 1
    with pytest.raises(Conflict) as e:
        grn(boss, po, loc_a1, [RL(v1, 4)])
    assert e.value.code == "idempotency_conflict"


def test_a_double_submit_posts_once(po, boss, accounts, loc_a1, v1):
    results = []
    for _ in range(2):
        results.append(grn(boss, po, loc_a1, [RL(v1, 2)]).pk)
    assert len(set(results)) == 1 and qty(v1, loc_a1) == 2


def test_direct_receipt_without_an_order_needs_its_own_permission(company, branch_a, boss, make_user, roles, grant, supplier, accounts, loc_a1, v1):
    receiver = Role.objects.create(name="Receiver", permissions=["purchasing.receipt.create", "inventory.stock.post", "accounting.journal.post"])
    clerk = grant(make_user("clerk@x.com"), receiver, company).user
    with pytest.raises(PermissionFailure):
        receiving.receive_goods(actor=clerk, company=company, branch=branch_a, supplier=supplier, purchase_order=None, location=loc_a1,
                                client_key="d1", received_at=RECEIVED_AT, lines=[RL(v1, 1, 5)])
    g = receiving.receive_goods(actor=boss, company=company, branch=branch_a, supplier=supplier, purchase_order=None, location=loc_a1,
                                client_key="d1", received_at=RECEIVED_AT, lines=[RL(v1, 1, 5)])
    assert g.purchase_order_id is None and qty(v1, loc_a1) == 1


def test_a_direct_receipt_must_state_its_cost(company, branch_a, boss, supplier, accounts, loc_a1, v1):
    with pytest.raises(ValidationFailure) as e:
        receiving.receive_goods(actor=boss, company=company, branch=branch_a, supplier=supplier, purchase_order=None, location=loc_a1,
                                client_key="d2", received_at=RECEIVED_AT, lines=[RL(v1, 1)])
    assert e.value.code == "unit_cost_required"


def test_the_location_must_be_in_the_receiving_branch(po, boss, accounts, loc_b1, v1):
    with pytest.raises(ValidationFailure) as e:
        grn(boss, po, loc_b1, [RL(v1, 1)])
    assert e.value.code == "location_branch_mismatch"


def test_receiving_needs_purchasing_accounts_and_writes_nothing_without_them(po, boss, loc_a1, v1):
    with pytest.raises(Conflict) as e:
        grn(boss, po, loc_a1, [RL(v1, 1)])
    assert e.value.code == "purchasing_accounts_missing"
    assert qty(v1, loc_a1) == 0


def test_a_closed_period_refuses_the_receipt_and_leaves_no_stock_behind(po, boss, accounts, period, loc_a1, v1):
    from apps.accounting.services import periods
    periods.close_period(actor=boss, period=period)
    with pytest.raises(DomainError) as e:
        grn(boss, po, loc_a1, [RL(v1, 1)])
    assert getattr(e.value, "code", "") in {"period_closed", "no_open_period"}
    assert qty(v1, loc_a1) == 0 and not GoodsReceipt.objects.unscoped().exists()


def test_batch_tracked_goods_need_a_batch_and_reuse_an_existing_one(company, boss, unit, po, supplier, branch_a, accounts, loc_a1, policy, manager):
    p = cat.create_product(actor=boss, company=company, name="Milk", unit=unit, sku="MLK", track_batches=True, track_expiry=True)
    mv = p.default_variant()
    o = approve_po(orders.create_order(actor=boss, company=company, branch=branch_a, supplier=supplier, order_date=ORDER_DATE,
                                       lines=[orders.OrderLineIn(mv.pk, D(20), D(2))]), boss, manager)
    with pytest.raises(ValidationFailure) as e:
        grn(boss, o, loc_a1, [RL(mv, 5)])
    assert e.value.code == "batch_required"
    with pytest.raises(ValidationFailure) as e:
        grn(boss, o, loc_a1, [RL(mv, 5, batch_number="B1")])
    assert e.value.code == "expiry_required"
    grn(boss, o, loc_a1, [RL(mv, 5, batch_number="B1", expiry_on=date(2027, 1, 31))], key="a")
    grn(boss, o, loc_a1, [RL(mv, 5, batch_number="B1", expiry_on=date(2027, 1, 31))], key="b")
    assert Batch.objects.unscoped().filter(variant=mv).count() == 1
    assert qty(mv, loc_a1) == 10


def test_batch_details_for_an_untracked_product_are_refused(po, boss, accounts, loc_a1, v1):
    with pytest.raises(ValidationFailure) as e:
        grn(boss, po, loc_a1, [RL(v1, 1, batch_number="X")])
    assert e.value.code == "not_batch_tracked"


# --- correcting and closing ---------------------------------------------------------------------------------
def test_reversing_a_receipt_takes_the_stock_and_the_accrual_back_and_reopens_the_quantity(po, boss, accounts, loc_a1, v1):
    g = grn(boss, po, loc_a1, [RL(v1, 10)])
    r = receiving.reverse_receipt(actor=boss, receipt=g, reason="Wrong delivery note")
    assert qty(v1, loc_a1) == 0 and r.reason == "Wrong delivery note"
    assert {ln.received_quantity for ln in PurchaseOrderLine.objects.unscoped().filter(order=po, variant=v1)} == {D(0)}
    net = sum(ln.debit - ln.credit for ln in JournalLine.objects.unscoped().all())
    assert net == 0
    with pytest.raises(Conflict) as e:
        receiving.reverse_receipt(actor=boss, receipt=g, reason="again")
    assert e.value.code == "already_reversed"


def test_a_receipt_cannot_be_reversed_once_the_stock_has_gone(po, boss, accounts, loc_a1, v1, move):
    from apps.inventory.tests.conftest import issue
    g = grn(boss, po, loc_a1, [RL(v1, 10)])
    issue(move, v1, loc_a1, 4)
    with pytest.raises(DomainError):
        receiving.reverse_receipt(actor=boss, receipt=g, reason="oops")
    assert qty(v1, loc_a1) == 6
    assert not receiving.GoodsReceiptReversal.objects.unscoped().exists()


def test_reversal_needs_a_reason_and_its_own_permission(po, boss, accounts, loc_a1, v1, make_user):
    g = grn(boss, po, loc_a1, [RL(v1, 1)])
    with pytest.raises(ValidationFailure):
        receiving.reverse_receipt(actor=boss, receipt=g, reason=" ")
    with pytest.raises(PermissionFailure):
        receiving.reverse_receipt(actor=make_user("z@x.com"), receipt=g, reason="x")


def test_closing_an_order_stops_further_receiving_and_cannot_be_undone_by_reversal(po, boss, accounts, loc_a1, v1):
    g = grn(boss, po, loc_a1, [RL(v1, 4)])
    orders.close_order(actor=boss, order=po, reason="Supplier short-shipped the rest")
    po.refresh_from_db()
    assert po.status == "completed"
    with pytest.raises(Conflict) as e:
        grn(boss, po, loc_a1, [RL(v1, 1)], key="late")
    assert e.value.code == "po_not_open"
    with pytest.raises(Conflict) as e:
        receiving.reverse_receipt(actor=boss, receipt=g, reason="x")
    assert e.value.code == "order_closed"


def test_cancelling_is_allowed_only_before_anything_is_received(po, boss, accounts, loc_a1, v1):
    grn(boss, po, loc_a1, [RL(v1, 1)])
    with pytest.raises(Conflict) as e:
        orders.cancel_order(actor=boss, order=po, reason="changed mind")
    assert e.value.code == "already_received"


# --- API ----------------------------------------------------------------------------------------------------
def test_http_flow_supplier_order_receipt(company, branch_a, boss, manager, policy, accounts, loc_a1, v1):
    c = APIClient()
    c.force_authenticate(boss)
    s = c.post("/api/v1/purchasing/suppliers/", {"company": company.pk, "code": "H1", "name": "HTTP Supplier"}, format="json")
    assert s.status_code == 201, s.content
    o = c.post("/api/v1/purchasing/orders/", {"company": company.pk, "branch": branch_a.pk, "supplier": s.json()["id"], "order_date": "2026-11-14",
                                              "lines": [{"variant": v1.pk, "quantity": "5", "unit_cost": "20"}]}, format="json")
    assert o.status_code == 201, o.content
    oid = o.json()["id"]
    assert c.post(f"/api/v1/purchasing/orders/{oid}/submit/").status_code == 200
    m = APIClient()
    m.force_authenticate(manager)
    from apps.core.models import ApprovalRequest
    rid = ApprovalRequest.objects.unscoped().get(doc_type="purchase_order", doc_id=str(oid)).pk
    assert m.post(f"/api/v1/approvals/{rid}/approve/", {}, format="json").status_code == 200
    r = c.post("/api/v1/purchasing/receipts/", {"company": company.pk, "branch": branch_a.pk, "supplier": s.json()["id"], "purchase_order": oid,
                                                "location": loc_a1.pk, "client_key": "http-1", "received_at": "2026-11-15T09:00:00Z",
                                                "lines": [{"variant": v1.pk, "quantity": "5"}]}, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["total_value"] == "100.0000" and r.json()["lines"][0]["unit_cost"] == "20.0000"
    again = c.post("/api/v1/purchasing/receipts/", {"company": company.pk, "branch": branch_a.pk, "supplier": s.json()["id"], "purchase_order": oid,
                                                    "location": loc_a1.pk, "client_key": "http-1", "received_at": "2026-11-15T09:00:00Z",
                                                    "lines": [{"variant": v1.pk, "quantity": "5"}]}, format="json")
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"]
    got = c.get(f"/api/v1/purchasing/orders/{oid}/").json()
    assert got["receipt_state"] == "fully_received"
    assert {"track_batches", "track_expiry", "sku", "received_quantity"} <= set(got["lines"][0])
    assert len(c.get("/api/v1/purchasing/receipts/").json()["results"]) == 1


def test_a_viewer_can_read_but_not_create_and_branch_scope_applies(company, branch_a, branch_b, boss, po, make_user, roles, grant):
    pv = Role.objects.create(name="PurchViewer", permissions=["purchasing.supplier.view", "purchasing.order.view", "core.branch.view", "core.company.view"])
    viewer = grant(make_user("view@x.com"), pv, company, branch_b).user
    c = APIClient()
    c.force_authenticate(viewer)
    assert c.post("/api/v1/purchasing/suppliers/", {"company": company.pk, "code": "V", "name": "V"}, format="json").status_code == 403
    assert c.get(f"/api/v1/purchasing/orders/{po.pk}/").status_code == 404  # an order of branch A is invisible to a branch B user
    assert c.get("/api/v1/purchasing/suppliers/").status_code == 200  # suppliers are company-wide
