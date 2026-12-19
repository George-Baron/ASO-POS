"""Supplier scorecards, worked out from what happened: receipts against their order dates, quantities received against ordered, and inspection results."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from apps.purchasing.models import GoodsReceipt, PurchaseOrderLine
from apps.quality.selectors.rates import pass_rate_by_supplier
from apps.suppliers.models import SupplierDocument


def _pct(a, b):
    return None if not b else (Decimal(a) / Decimal(b) * 100).quantize(Decimal("0.01"))


def scorecard(company_id: int, supplier_id: int) -> dict:
    recs = list(GoodsReceipt.objects.unscoped().filter(company_id=company_id, supplier_id=supplier_id, purchase_order__expected_date__isnull=False)
                .select_related("purchase_order"))
    on_time = sum(1 for r in recs if r.received_at.date() <= r.purchase_order.expected_date)
    po_ids = set(GoodsReceipt.objects.unscoped().filter(company_id=company_id, supplier_id=supplier_id, purchase_order__isnull=False).values_list("purchase_order_id", flat=True))
    ordered = received = Decimal(0)
    for q, rq in PurchaseOrderLine.objects.unscoped().filter(order_id__in=po_ids).values_list("quantity", "received_quantity"):
        ordered += q
        received += min(rq, q)
    q = pass_rate_by_supplier(company_id).get(supplier_id)
    parts = {"on_time_rate": _pct(on_time, len(recs)), "fill_rate": _pct(received, ordered), "quality_pass_rate": q["pass_rate"] if q else None}
    known = [Decimal(str(v)) for v in parts.values() if v is not None]
    return {"supplier": supplier_id, **{k: (str(v) if v is not None else None) for k, v in parts.items()},
            "receipts_with_due_date": len(recs), "receipts_on_time": on_time, "units_ordered": f"{ordered:f}", "units_received": f"{received:f}",
            "inspections": q["inspected"] if q else 0, "inspections_passed": q["passed"] if q else 0,
            "overall": str((sum(known) / len(known)).quantize(Decimal("0.01"))) if known else None}


def expiring_documents(company_id: int, within_days: int = 30, today: date | None = None) -> list[dict]:
    today = today or date.today()
    qs = SupplierDocument.objects.unscoped().filter(profile__company_id=company_id, expires_on__isnull=False, expires_on__lte=today + timedelta(days=within_days)).select_related("profile__supplier")
    return [{"id": d.pk, "supplier": d.profile.supplier_id, "supplier_name": d.profile.supplier.name, "doc_type": d.doc_type, "number": d.number, "expires_on": str(d.expires_on),
             "expired": d.expires_on < today} for d in qs.order_by("expires_on")]
