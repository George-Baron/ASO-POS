# ruff: noqa: F811
"""Low stock, purchases, production and payroll-cost reports, the reorder levels behind low stock, and CSV export."""

from datetime import UTC, date, datetime
from decimal import Decimal as Dec

import pytest

from apps.accounting.tests.conftest import coa  # noqa: F401
from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.inventory.models import StockMove
from apps.inventory.services import reorder
from apps.manufacturing.models import Bom, ProductionOrder, ProductionReceipt
from apps.payroll.models import PayrollRuleSet, PayRun
from apps.purchasing.models import Supplier, SupplierBill, SupplierBillReversal
from apps.reports.selectors import more
from apps.reports.tests.test_reports import sale  # noqa: F401
from apps.sales.tests.conftest import D

pytestmark = pytest.mark.django_db
U = "/api/v1/reports/"
DAY = date(2026, 11, 15)


def test_low_stock_lists_items_at_or_below_their_level(boss, company, branch_a, sale, v1, v2):
    # the sale leaves v1 and v2 with some stock; set a level above v1's stock and one far below v2's
    from apps.inventory.models import StockQuant
    have1 = sum(q.quantity for q in StockQuant.objects.unscoped().filter(branch=branch_a, variant=v1))
    have2 = sum(q.quantity for q in StockQuant.objects.unscoped().filter(branch=branch_a, variant=v2))
    reorder.set_level(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, min_quantity=have1 + 5, reorder_quantity=20)
    reorder.set_level(actor=boss, company=company, branch=branch_a, variant_id=v2.pk, min_quantity=0)
    r = more.low_stock(boss, company.pk)
    assert r["checked"] == 2
    assert [x["sku"] for x in r["rows"]] == [v1.sku] or have2 == 0
    row = r["rows"][0]
    assert row["sku"] == v1.sku and row["on_hand"] == have1 and row["shortfall"] == D(5) and row["reorder_quantity"] == D(20)


def test_setting_a_level_again_changes_it_and_bad_numbers_are_refused(boss, company, branch_a, v1):
    reorder.set_level(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, min_quantity=3)
    lv = reorder.set_level(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, min_quantity=7)
    assert lv.min_quantity == D(7)
    from apps.inventory.models import ReorderLevel
    assert ReorderLevel.objects.unscoped().count() == 1
    for bad in ("-1", "abc", "1.00001", "NaN"):
        with pytest.raises(ValidationFailure):
            reorder.set_level(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, min_quantity=bad)
    with pytest.raises(ValidationFailure) as e:
        reorder.set_level(actor=boss, company=company, branch=branch_a, variant_id=999999, min_quantity=1)
    assert e.value.code == "unknown_variant"
    reorder.remove_level(actor=boss, level=lv)
    assert ReorderLevel.objects.unscoped().count() == 0


def _bill(company, branch, boss, supplier, ref, total, when=DAY, variance="0"):
    return SupplierBill.objects.unscoped().create(company=company, branch=branch, reference=ref, supplier=supplier, supplier_invoice_no=ref, invoice_date=when, due_date=when,
                                                  client_key=ref, request_hash="h", total=Dec(total), variance_total=Dec(variance), created_by=boss)


def test_purchases_group_by_supplier_and_leave_out_reversed_bills_and_other_days(boss, company, branch_a):
    s1 = Supplier.objects.unscoped().create(company=company, code="S1", name="Alpha")
    s2 = Supplier.objects.unscoped().create(company=company, code="S2", name="Beta")
    _bill(company, branch_a, boss, s1, "B1", "100", variance="4")
    _bill(company, branch_a, boss, s1, "B2", "50")
    gone = _bill(company, branch_a, boss, s2, "B3", "999")
    SupplierBillReversal.objects.unscoped().create(bill=gone, reason="x", reversed_by=boss)
    _bill(company, branch_a, boss, s2, "B4", "70", when=date(2026, 11, 1))
    r = more.purchases(boss, company.pk, DAY, DAY)
    assert [(x["code"], x["bills"], x["total"], x["price_variance"]) for x in r["rows"]] == [("S1", 2, D(150), D(4))]
    assert r["totals"] == dict(bills=2, total=D(150), price_variance=D(4))
    wide = more.purchases(boss, company.pk, date(2026, 11, 1), DAY)
    assert [x["code"] for x in wide["rows"]] == ["S1", "S2"] and wide["totals"]["total"] == D(220)


def test_production_totals_good_units_and_cost_and_ignores_reversed_completions(boss, company, branch_a, loc_a1, v1, v2):
    bom = Bom.objects.unscoped().create(company=company, code="R1", name="Recipe", output_variant=v2, output_quantity=1)
    mv = StockMove.objects.unscoped().create(company=company, branch=branch_a, reference="M1", move_type="receipt", source_type="x", source_id="1", request_hash="h", posted_at=datetime(2026, 11, 15, 9, tzinfo=UTC))

    def order(ref, status="completed"):
        return ProductionOrder.objects.unscoped().create(company=company, branch=branch_a, reference=ref, bom=bom, output_variant=v2, planned_quantity=10, status=status, client_key=ref,
                                                         request_hash="h", source_location=loc_a1, output_location=loc_a1, created_by=boss)

    def receipt(o, good, mat, conv, rej="0"):
        return ProductionReceipt.objects.unscoped().create(order=o, move=mv, good_quantity=Dec(good), rejected_quantity=Dec(rej), materials_cost=Dec(mat), conversion_cost=Dec(conv),
                                                           unit_cost=(Dec(mat) + Dec(conv)) / Dec(good), created_by=boss)

    receipt(order("O1"), "10", "80", "20", rej="1")
    receipt(order("O2"), "5", "40", "10")
    from apps.manufacturing.models import ProductionReceiptReversal
    ProductionReceiptReversal.objects.unscoped().create(receipt=receipt(order("O3"), "9", "900", "0"), reason="x", reversed_by=boss)
    order("O4", status="in_progress")
    r = more.production(boss, company.pk, date(2026, 11, 1), date(2026, 12, 31))
    row = r["rows"][0]
    assert (row["orders"], row["good"], row["rejected"], row["materials_cost"], row["conversion_cost"], row["total_cost"]) == (2, D(15), D(1), D(120), D(30), D(150))
    assert row["average_unit_cost"] == D(10) and r["open_orders"] == 1 and r["totals"] == dict(orders=2, total_cost=D(150))


def test_payroll_cost_counts_only_posted_or_paid_runs_in_the_period(boss, company, branch_a, coa):
    rs = PayrollRuleSet.objects.unscoped().create(company=company, name="T", valid_from=date(2026, 1, 1), basic_account=next(iter(coa.values())), created_by=boss)

    def run(ref, status, posted, gross, employer):
        return PayRun.objects.unscoped().create(company=company, branch=branch_a, reference=ref, period_start=date(2026, 11, 1), period_end=date(2026, 11, 30), rule_set=rs, status=status,
                                                client_key=ref, total_gross=Dec(gross), total_deductions=Dec(10), total_tax=Dec(20), total_net=Dec(gross) - 30, total_employer=Dec(employer),
                                                created_by=boss, posted_on=posted)

    run("P1", "posted", date(2026, 11, 30), "1000", "100")
    run("P2", "paid", date(2026, 11, 30), "500", "50")
    run("P3", "reversed", date(2026, 11, 30), "9999", "0")
    run("P4", "calculated", None, "9999", "0")
    run("P5", "posted", date(2026, 10, 31), "9999", "0")
    r = more.payroll_cost(boss, company.pk, date(2026, 11, 1), date(2026, 11, 30))
    assert [x["reference"] for x in r["rows"]] == ["P1", "P2"]
    assert r["totals"] == dict(gross=D(1500), deductions=D(20), tax=D(40), net=D(1440), employer_cost=D(150), total_cost=D(1650))


def test_each_report_needs_its_own_permission(make_user, grant, roles, company):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    for call in (lambda: more.low_stock(u, company.pk), lambda: more.purchases(u, company.pk, DAY, DAY),
                 lambda: more.production(u, company.pk, DAY, DAY), lambda: more.payroll_cost(u, company.pk, DAY, DAY)):
        with pytest.raises(PermissionFailure):
            call()


def test_reports_over_the_api_and_csv_export_is_formula_safe(api_as, boss, company, branch_a, v1):
    s = Supplier.objects.unscoped().create(company=company, code="S1", name="=HYPERLINK(\"http://x\")")
    _bill(company, branch_a, boss, s, "B1", "100")
    a = api_as(boss)
    j = a.get(U + f"purchases/?company={company.pk}&date_from=2026-11-15&date_to=2026-11-15").json()
    assert j["totals"]["total"] == "100.0000"
    c = a.get(U + f"purchases/?company={company.pk}&date_from=2026-11-15&date_to=2026-11-15&export=csv")
    assert c.status_code == 200 and c["Content-Type"].startswith("text/csv")
    lines = c.content.decode().splitlines()
    assert lines[0] == "code,name,bills,total,price_variance"
    assert lines[1].startswith("S1,\"'=HYPERLINK") and lines[1].endswith(",1,100.0000,0.0000")
    reorder.set_level(actor=boss, company=company, branch=branch_a, variant_id=v1.pk, min_quantity=5)
    low = a.get(U + f"low-stock/?company={company.pk}").json()
    assert low["checked"] == 1
    assert a.get(U + f"production/?company={company.pk}&date_from=2026-11-15&date_to=2026-11-15").json()["rows"] == []
    assert a.get(U + f"payroll-cost/?company={company.pk}&date_from=2026-11-15&date_to=2026-11-15").json()["rows"] == []
    assert a.get(U + f"purchases/?company={company.pk}&date_from=2026-11-16&date_to=2026-11-15").status_code == 400


def test_reorder_levels_over_the_api(api_as, boss, company, branch_a, v1):
    a = api_as(boss)
    body = dict(company=company.pk, branch=branch_a.pk, variant=v1.pk, min_quantity="4", reorder_quantity="10")
    r = a.post("/api/v1/inventory/reorder-levels/", body, format="json")
    assert r.status_code == 201 and r.json()["min_quantity"] == "4.0000"
    assert len(a.get(f"/api/v1/inventory/reorder-levels/?branch={branch_a.pk}").json()["results"]) == 1
    assert a.post("/api/v1/inventory/reorder-levels/", {**body, "min_quantity": "-2"}, format="json").status_code == 400
    assert a.delete(f"/api/v1/inventory/reorder-levels/{r.json()['id']}/").status_code == 204
