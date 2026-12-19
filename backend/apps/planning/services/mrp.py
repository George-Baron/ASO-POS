"""Run MRP for a branch. A shortage becomes a requisition (a suggestion to buy) that a buyer turns into an order; this code never creates a purchase order."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.db import transaction

from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac
from apps.inventory.services import availability
from apps.manufacturing.models import ProductionOrderComponent
from apps.planning.models import MrpLine, MrpRun
from apps.purchasing.services import requisitions

RUN = "planning.mrp.run"
ZERO = Decimal(0)


def demand(branch: Branch) -> dict[int, Decimal]:
    """Materials still to be issued on draft, released and in-progress production orders of this branch."""
    need: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for v, planned, issued in (ProductionOrderComponent.objects.unscoped().filter(order__branch=branch, order__status__in=["draft", "released", "in_progress"])
                               .values_list("variant_id", "planned_quantity", "issued_quantity")):
        if planned > issued:
            need[v] += planned - issued
    return dict(need)


def run_mrp(*, actor, company: Company, branch: Branch, client_key: str) -> tuple[MrpRun, bool]:
    rbac.require_perm(actor, RUN, company.pk, branch.pk)
    key = (client_key or "").strip()
    if not key or len(key) > 64:
        raise ValidationFailure("A client key of 1 to 64 characters is required.", code="client_key_required")
    if branch.company_id != company.pk:
        raise ValidationFailure("That branch belongs to a different company.", code="branch_company_mismatch")
    ex = MrpRun.objects.unscoped().filter(company=company, client_key=key).first()
    if ex is not None:
        return ex, False
    with transaction.atomic():
        need, incoming = demand(branch), requisitions.on_order(branch)
        run = MrpRun.objects.unscoped().create(company=company, branch=branch, client_key=key, created_by=actor,
                                               reference=numbering.allocate(company=company, doc_type="mrp_run", branch=branch))
        short, lines = [], []
        for v, req in sorted(need.items()):
            avail, inc = availability.available(branch.pk, v), incoming.get(v, ZERO)
            gap = max(req - avail - inc, ZERO)
            lines.append(MrpLine(run=run, variant_id=v, required=req, available=avail, incoming=inc, shortage=gap))
            if gap > 0:
                short.append((v, gap))
        MrpLine.objects.unscoped().bulk_create(lines)
        if short:
            run.requisition = requisitions.create(actor=actor, company=company, branch=branch, client_key=f"mrp-{run.pk}-{key}"[:64], lines=short,
                                                  note=f"From MRP run {run.reference}", source="mrp")
            run.save(update_fields=["requisition", "updated_at"])
        audit.record(action="planning.mrp.run", actor=actor, obj=run, extra={"items": len(lines), "short": len(short), "requisition": run.requisition_id})
    return run, True
