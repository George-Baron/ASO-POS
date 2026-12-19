"""Quality figures read from the inspections themselves."""
from __future__ import annotations

from decimal import Decimal

from apps.quality.models import Inspection


def pass_rate_by_supplier(company_id: int) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for sid, st in Inspection.objects.unscoped().filter(company_id=company_id, supplier_id__isnull=False).exclude(status="open").values_list("supplier_id", "status"):
        d = out.setdefault(sid, {"inspected": 0, "passed": 0})
        d["inspected"] += 1
        d["passed"] += st == "passed"
    for d in out.values():
        d["pass_rate"] = (Decimal(d["passed"]) / d["inspected"] * 100).quantize(Decimal("0.01"))
    return out
