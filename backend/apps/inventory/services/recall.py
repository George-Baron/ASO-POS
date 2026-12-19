"""Recalls: one action holds all remaining stock of the named batches and lists where each unit went.

``start_recall`` puts a hold on every unit still on hand, in every branch, of the named batches. ``trace`` lists every
stock move that touched those batches (receipts, transfers, issues, adjustments). Sales and customers are added by the
sales module (``sales.services.recall_trace``), because inventory may not read sales.
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, numbering, rbac
from apps.inventory.models import Recall, RecallBatch, StockHoldEvent, StockMoveLine, StockQuant
from apps.inventory.services import availability as av
from apps.inventory.services import holds

MANAGE = "inventory.recall.manage"
ZERO = 0


def start_recall(*, actor, company: Company, batch_ids: list[int], reason: str) -> tuple[Recall, list[StockHoldEvent]]:
    rbac.require_perm(actor, MANAGE, company.pk)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationFailure("Say why the batches are being recalled.", code="reason_required")
    ids = sorted(set(batch_ids or []))
    if not ids:
        raise ValidationFailure("Name at least one batch.", code="no_batches")
    facts = catalog_sel.batch_facts(ids)
    batches = [b for b in facts.values() if b.company_id == company.pk]
    if len(batches) != len(ids):
        raise ValidationFailure("One of those batches does not exist in this company.", code="unknown_batch")
    with transaction.atomic():
        ref = numbering.allocate(company=company, doc_type="recall")
        rc = Recall.objects.unscoped().create(company=company, reference=ref, reason=reason[:500], created_by=actor)
        RecallBatch.objects.unscoped().bulk_create([RecallBatch(recall=rc, batch_id=b.id) for b in batches])
        placed: list[StockHoldEvent] = []
        for b in sorted(batches, key=lambda b: b.id):
            per_branch = (StockQuant.objects.unscoped().filter(company_id=company.pk, variant_id=b.variant_id, batch_id=b.id, quantity__gt=0)
                          .values("branch_id").annotate(q=Sum("quantity")))
            for row in per_branch:
                branch = Branch.objects.unscoped().get(pk=row["branch_id"])
                av.lock_item(branch.pk, b.variant_id)
                already = sum((v for (hb, _l), v in av._net_held(branch.pk, b.variant_id).items() if hb == b.id), ZERO)
                want = row["q"] - already
                if want > 0:
                    placed.append(holds.place_hold(actor=actor, company=company, branch=branch, variant_id=b.variant_id, quantity=want, reason_code="recall",
                                                   batch_id=b.id, note=f"Recall {ref}", recall=rc))
        audit.record(action="inventory.recall.started", actor=actor, obj=rc, extra={"batches": [b.batch_number for b in batches], "holds": len(placed)})
    return rc, placed


def trace(*, actor, recall: Recall) -> list[dict]:
    rbac.require_perm(actor, MANAGE, recall.company_id)
    ids = list(RecallBatch.objects.unscoped().filter(recall=recall).values_list("batch_id", flat=True))
    rows = (StockMoveLine.objects.unscoped().filter(batch_id__in=ids).select_related("move", "batch", "variant", "from_location", "to_location").order_by("move__posted_at", "move_id", "line_no"))
    return [{"batch": r.batch.batch_number, "sku": r.variant.sku, "move": r.move.reference, "move_type": r.move.move_type, "source_type": r.move.source_type, "source_id": r.move.source_id,
             "branch": r.move.branch_id, "from": r.from_location.code if r.from_location else "", "to": r.to_location.code if r.to_location else "",
             "quantity": f"{r.quantity:f}", "posted_at": r.move.posted_at.isoformat()} for r in rows]


def close_recall(*, actor, recall: Recall, note: str) -> Recall:
    rbac.require_perm(actor, MANAGE, recall.company_id)
    if not (note or "").strip():
        raise ValidationFailure("A closing note is required.", code="reason_required")
    with transaction.atomic():
        r = Recall.objects.unscoped().select_for_update().get(pk=recall.pk)
        if r.status != "open":
            raise Conflict("This recall is already closed.", code="already_closed")
        still = [h for h in holds.open_holds(r.company_id) if h["recall"] == r.pk]
        if still:
            raise Conflict("Some recalled stock is still on hold. Release or write it off first.", code="holds_open", extra={"holds": len(still)})
        r.status, r.closed_at, r.closing_note = "closed", timezone.now(), note.strip()[:500]
        r.save(update_fields=["status", "closed_at", "closing_note"])
        audit.record(action="inventory.recall.closed", actor=actor, obj=r)
    return r
