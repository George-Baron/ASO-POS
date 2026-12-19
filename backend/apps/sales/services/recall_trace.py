"""Recall tracing for sales: which customers received units of a recalled batch.

Inventory lists every stock move of the batches; this adds the sale behind each issue and the customer it was for
(``customer_id`` is empty for a walk-in; names are looked up by the caller from the customer list).
Sales that were later returned or voided are still listed (their reversal moves are not subtracted yet; see KNOWN-GAPS).
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from apps.inventory.services import recall as inv_recall
from apps.sales.models import Sale


def trace_sales(*, actor, recall) -> dict:
    rows = [r for r in inv_recall.trace(actor=actor, recall=recall) if r["source_type"] == "sale" and r["move_type"] == "issue"]
    sales = {str(s.pk): s for s in Sale.objects.unscoped().filter(pk__in=[int(r["source_id"]) for r in rows if str(r["source_id"]).isdigit()])}
    per_customer: dict = defaultdict(lambda: {"quantity": Decimal(0), "sales": set()})
    detail = []
    for r in rows:
        s = sales.get(str(r["source_id"]))
        if s is None:
            continue
        cust = s.customer_id
        q = Decimal(r["quantity"])
        detail.append({"sale": s.receipt_no, "sale_id": s.pk, "customer_id": cust, "batch": r["batch"], "sku": r["sku"], "quantity": r["quantity"],
                       "sold_at": r["posted_at"]})
        per_customer[cust]["quantity"] += q
        per_customer[cust]["sales"].add(s.pk)
    return {"detail": detail, "by_customer": [{"customer_id": k, "quantity": f"{v['quantity']:f}", "sales": sorted(v["sales"])} for k, v in sorted(per_customer.items(), key=lambda kv: (kv[0] is None, kv[0] or 0))]}
