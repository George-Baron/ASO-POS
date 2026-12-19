"""Production orders.

draft -> released -> in progress (once materials are issued) -> completed. Issuing materials moves stock out through the
ledger and into work in progress (Dr WIP, Cr inventory, at the cost the ledger says the units had). Completing receives
the finished goods at the cost of everything put in, materials plus the labour and overhead entered, and clears work in
progress (Dr inventory, Cr WIP and conversion). The cost of any rejected units stays in the good units. Nothing is edited:
an issue or a completion is corrected by reversing it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounting.models import JournalEntry
from apps.accounting.services.posting import JLine, post_entry, reverse_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import audit, numbering, rbac
from apps.core.services.status_triggers import status_change
from apps.inventory.models import StockMoveLine
from apps.inventory.services import ledger
from apps.manufacturing.models import (
    Bom,
    BomComponent,
    ManufacturingAccounts,
    ProductionIssue,
    ProductionIssueReversal,
    ProductionOrder,
    ProductionOrderComponent,
    ProductionReceipt,
    ProductionReceiptReversal,
    QualityCheck,
)
from apps.manufacturing.services.boms import qty

MANAGE, ISSUE, COMPLETE = "manufacturing.order.manage", "manufacturing.order.issue", "manufacturing.order.complete"
FOUR, ZERO = Decimal("0.0001"), Decimal(0)


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class IssueIn:
    variant_id: int
    quantity: Decimal | str


def _h(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), default=str).encode()).hexdigest()


def _accounts(company_id: int) -> ManufacturingAccounts:
    a = ManufacturingAccounts.objects.unscoped().filter(company_id=company_id).first()
    if a is None:
        raise Conflict("Set the manufacturing accounts first.", code="manufacturing_accounts_missing")
    return a


def _lock(order: ProductionOrder) -> ProductionOrder:
    return ProductionOrder.objects.unscoped().select_for_update().get(pk=order.pk)


def active_receipt(order: ProductionOrder) -> ProductionReceipt | None:
    return ProductionReceipt.objects.unscoped().filter(order=order, reversal__isnull=True).first()


def active_issues(order: ProductionOrder) -> list[ProductionIssue]:
    return list(ProductionIssue.objects.unscoped().filter(order=order, reversal__isnull=True).order_by("pk"))


def create_order(*, actor, company: Company, branch: Branch, bom: Bom, planned_quantity, source_location: StockLocation, output_location: StockLocation,
                 client_key: str, memo: str = "") -> tuple[ProductionOrder, bool]:
    rbac.require_perm(actor, MANAGE, company.pk, branch.pk)
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if bom.company_id != company.pk or not bom.is_active:
        raise ValidationFailure("Choose an active recipe.", code="unknown_bom")
    planned = qty(planned_quantity, "Quantity to make")
    for loc, role in ((source_location, "Materials location"), (output_location, "Finished goods location")):
        if loc.company_id != company.pk or loc.branch_id != branch.pk or not loc.is_active:
            raise ValidationFailure(f"{role} must be an active location of this branch.", code="bad_location")
    h = _h(bom.pk, str(planned), source_location.pk, output_location.pk, memo)
    if (ex := ProductionOrder.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        return _replay(ex, h)
    try:
        with transaction.atomic():
            order = ProductionOrder.objects.unscoped().create(
                company=company, branch=branch, bom=bom, output_variant_id=bom.output_variant_id, planned_quantity=planned, client_key=key, request_hash=h,
                source_location=source_location, output_location=output_location, memo=(memo or "").strip()[:500], created_by=actor,
                reference=numbering.allocate(company=company, doc_type="production_order", branch=branch))
            runs = planned / bom.output_quantity
            ProductionOrderComponent.objects.unscoped().bulk_create([
                ProductionOrderComponent(order=order, variant_id=c.variant_id, planned_quantity=_q(c.quantity * runs * (1 + c.scrap_percent / 100)))
                for c in BomComponent.objects.unscoped().filter(bom=bom).order_by("pk")])
            audit.record(action="manufacturing.order.created", actor=actor, obj=order, after={"reference": order.reference, "planned": str(planned)})
    except IntegrityError:
        if (ex := ProductionOrder.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
            return _replay(ex, h)
        raise
    return order, True


def _replay(order: ProductionOrder, h: str):
    if order.request_hash != h:
        raise Conflict("That client key was already used for a different production order.", code="key_reused")
    return order, False


def release_order(*, actor, order: ProductionOrder) -> ProductionOrder:
    rbac.require_perm(actor, MANAGE, order.company_id, order.branch_id)
    with transaction.atomic():
        order = _lock(order)
        if order.status != "draft":
            raise Conflict("Only a draft order can be released.", code="not_draft")
        order.status = "released"
        with status_change(actor, 'released'):
            order.save(update_fields=["status", "updated_at"])
        audit.record(action="manufacturing.order.released", actor=actor, obj=order)
    return order


def cancel_order(*, actor, order: ProductionOrder, reason: str) -> ProductionOrder:
    rbac.require_perm(actor, MANAGE, order.company_id, order.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to cancel an order.", code="reason_required")
    with transaction.atomic():
        order = _lock(order)
        if order.status not in ("draft", "released", "in_progress"):
            raise Conflict("This order can no longer be cancelled.", code="not_cancellable")
        if active_issues(order):
            raise Conflict("Materials have been issued. Reverse the issues first.", code="has_issues")
        order.status, order.cancel_reason = "cancelled", reason
        order.save(update_fields=["status", "cancel_reason", "updated_at"])
        audit.record(action="manufacturing.order.cancelled", actor=actor, obj=order, extra={"reason": reason})
    return order


def issue_materials(*, actor, order: ProductionOrder, client_key: str, lines: list[IssueIn], entry_date: date | None = None) -> tuple[ProductionIssue, bool]:
    rbac.require_perm(actor, ISSUE, order.company_id, order.branch_id)
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if not lines:
        raise ValidationFailure("Choose the materials to issue.", code="no_lines")
    clean: dict[int, Decimal] = {}
    for i, ln in enumerate(lines, 1):
        if ln.variant_id in clean:
            raise ValidationFailure("A material appears twice.", code="duplicate_component")
        clean[ln.variant_id] = qty(ln.quantity, f"Line {i} quantity")
    h = _h(sorted((v, str(q)) for v, q in clean.items()), str(entry_date))
    if (ex := ProductionIssue.objects.unscoped().filter(order=order, client_key=key).first()) is not None:
        return _replay_issue(ex, h)
    accts = _accounts(order.company_id)
    try:
        with transaction.atomic():
            order = _lock(order)
            if order.status not in ("released", "in_progress"):
                raise Conflict("Materials can be issued only to a released order that is not finished.", code="not_open")
            comps = {c.variant_id: c for c in ProductionOrderComponent.objects.unscoped().select_for_update().filter(order=order)}
            for v, q in clean.items():
                c = comps.get(v)
                if c is None:
                    raise ValidationFailure("That material is not part of this order.", code="not_a_component")
                if c.issued_quantity + q > c.planned_quantity:
                    raise ValidationFailure(f"That is more than the order needs ({c.planned_quantity - c.issued_quantity} still to issue).", code="over_issue")
            move = ledger.post_move(actor=actor, company=order.company, branch=order.branch, move_type="issue", source_type="production_issue",
                                    source_id=f"{order.pk}:{key}", memo=order.reference,
                                    lines=[ledger.Line(variant_id=v, quantity=q, from_location_id=order.source_location_id) for v, q in clean.items()])
            costs = {ln.variant_id: ln.cost_amount for ln in StockMoveLine.objects.unscoped().filter(move=move)}
            total = sum(costs.values(), ZERO)
            issue = ProductionIssue.objects.unscoped().create(order=order, client_key=key, request_hash=h, move=move, cost=total, created_by=actor,
                                                              lines=[{"variant": v, "quantity": str(q), "cost": str(costs.get(v, ZERO))} for v, q in clean.items()])
            if total > 0:
                post_entry(actor=actor, company=order.company, branch=order.branch, entry_date=entry_date or timezone.localdate(), source_type="production_issue",
                           source_id=str(issue.pk), memo=f"{order.reference} materials",
                           lines=[JLine(accts.wip_id, debit=total, description=order.reference), JLine(accts.inventory_id, credit=total, description=order.reference)])
            for v, q in clean.items():
                c = comps[v]
                c.issued_quantity += q
                c.save(update_fields=["issued_quantity"])
            order.materials_cost += total
            order.status = "in_progress"
            with status_change(actor, 'materials issued or returned'):
                order.save(update_fields=["materials_cost", "status", "updated_at"])
            audit.record(action="manufacturing.order.issued", actor=actor, obj=order, after={"cost": str(total), "lines": len(clean)})
    except IntegrityError:
        if (ex := ProductionIssue.objects.unscoped().filter(order=order, client_key=key).first()) is not None:
            return _replay_issue(ex, h)
        raise
    return issue, True


def _replay_issue(issue: ProductionIssue, h: str):
    if issue.request_hash != h:
        raise Conflict("That client key was already used for a different issue.", code="key_reused")
    return issue, False


def _entry(company_id: int, source_type: str, source_id) -> JournalEntry | None:
    return JournalEntry.objects.unscoped().filter(company_id=company_id, source_type=source_type, source_id=str(source_id)).first()


def reverse_issue(*, actor, issue: ProductionIssue, reason: str) -> ProductionIssueReversal:
    order = issue.order
    rbac.require_perm(actor, ISSUE, order.company_id, order.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to reverse an issue.", code="reason_required")
    with transaction.atomic():
        order = _lock(order)
        if ProductionIssueReversal.objects.unscoped().filter(issue=issue).exists():
            raise Conflict("This issue has already been reversed.", code="already_reversed")
        if active_receipt(order) is not None or order.status == "completed":
            raise Conflict("Reverse the completion first.", code="order_completed")
        ledger.reverse_move(actor=actor, move=issue.move, reason=reason)
        if (e := _entry(order.company_id, "production_issue", issue.pk)) is not None:
            reverse_entry(actor=actor, entry=e, reason=reason, entry_date=e.entry_date)
        rev = ProductionIssueReversal.objects.unscoped().create(issue=issue, reason=reason, reversed_by=actor)
        comps = {c.variant_id: c for c in ProductionOrderComponent.objects.unscoped().select_for_update().filter(order=order)}
        for ln in issue.lines:
            c = comps[ln["variant"]]
            c.issued_quantity -= Decimal(ln["quantity"])
            c.save(update_fields=["issued_quantity"])
        order.materials_cost -= issue.cost
        if not active_issues(order) and order.status == "in_progress":
            order.status = "released"
        with status_change(actor, 'materials issued or returned'):
            order.save(update_fields=["materials_cost", "status", "updated_at"])
        audit.record(action="manufacturing.order.issue_reversed", actor=actor, obj=order, extra={"reason": reason})
    return rev


def record_quality_check(*, actor, order: ProductionOrder, checked_quantity, rejected_quantity=0, passed: bool, notes: str = "") -> QualityCheck:
    rbac.require_perm(actor, COMPLETE, order.company_id, order.branch_id)
    checked, rejected = qty(checked_quantity, "Checked quantity"), qty(rejected_quantity, "Rejected quantity", allow_zero=True)
    if rejected > checked:
        raise ValidationFailure("More rejected than checked.", code="bad_quantity")
    with transaction.atomic():
        order = _lock(order)
        if order.status != "in_progress":
            raise Conflict("Quality checks are recorded while an order is in progress.", code="not_in_progress")
        qc = QualityCheck.objects.unscoped().create(order=order, checked_quantity=checked, rejected_quantity=rejected, passed=bool(passed),
                                                    notes=(notes or "").strip()[:500], checked_by=actor)
        audit.record(action="manufacturing.order.checked", actor=actor, obj=order, after={"passed": bool(passed), "rejected": str(rejected)})
    return qc


def complete_order(*, actor, order: ProductionOrder, good_quantity, rejected_quantity=0, conversion_cost=0, entry_date: date | None = None) -> ProductionReceipt:
    rbac.require_perm(actor, COMPLETE, order.company_id, order.branch_id)
    good = qty(good_quantity, "Good quantity")
    rejected = qty(rejected_quantity, "Rejected quantity", allow_zero=True)
    conv = qty(conversion_cost, "Labour and overhead", allow_zero=True)
    accts = _accounts(order.company_id)
    with transaction.atomic():
        order = _lock(order)
        if order.status != "in_progress":
            raise Conflict("Only an order with materials issued can be completed.", code="not_in_progress")
        if good + rejected > order.planned_quantity:
            raise ValidationFailure(f"More than the {order.planned_quantity} planned.", code="over_production")
        if order.bom.requires_quality_check and not QualityCheck.objects.unscoped().filter(order=order, passed=True).exists():
            raise Conflict("This recipe needs a passed quality check before the order can be completed.", code="quality_check_required")
        if order.materials_cost + conv <= 0:
            raise ValidationFailure("Nothing has been put into this order, so there is no cost to give the goods.", code="no_cost")
        unit = _q((order.materials_cost + conv) / good)
        move = ledger.post_move(actor=actor, company=order.company, branch=order.branch, move_type="receipt", source_type="production_receipt", source_id=str(order.pk),
                                memo=order.reference, lines=[ledger.Line(variant_id=order.output_variant_id, quantity=good, to_location_id=order.output_location_id, unit_cost=unit)])
        stock_value = StockMoveLine.objects.unscoped().filter(move=move).aggregate(t=Sum("cost_amount"))["t"] or ZERO
        receipt = ProductionReceipt.objects.unscoped().create(order=order, move=move, good_quantity=good, rejected_quantity=rejected, materials_cost=order.materials_cost,
                                                              conversion_cost=conv, unit_cost=unit, created_by=actor)
        diff = stock_value - order.materials_cost  # what was added by labour and overhead, plus rounding in the unit cost
        lines = [JLine(accts.inventory_id, debit=stock_value, description=order.reference)]
        if order.materials_cost > 0:
            lines.append(JLine(accts.wip_id, credit=order.materials_cost, description=order.reference))
        if diff > 0:
            lines.append(JLine(accts.conversion_id, credit=diff, description=order.reference))
        elif diff < 0:
            lines.append(JLine(accts.conversion_id, debit=-diff, description=order.reference))
        post_entry(actor=actor, company=order.company, branch=order.branch, entry_date=entry_date or timezone.localdate(), source_type="production_receipt",
                   source_id=str(receipt.pk), memo=f"{order.reference} finished goods", lines=lines)
        order.status, order.good_quantity, order.rejected_quantity, order.conversion_cost = "completed", good, rejected, conv
        order.save(update_fields=["status", "good_quantity", "rejected_quantity", "conversion_cost", "updated_at"])
        audit.record(action="manufacturing.order.completed", actor=actor, obj=order, after={"good": str(good), "unit_cost": str(unit), "conversion": str(conv)})
    return receipt


def reverse_completion(*, actor, order: ProductionOrder, reason: str) -> ProductionReceiptReversal:
    rbac.require_perm(actor, COMPLETE, order.company_id, order.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to reverse a completion.", code="reason_required")
    with transaction.atomic():
        order = _lock(order)
        receipt = active_receipt(order)
        if receipt is None:
            raise Conflict("This order has not been completed.", code="not_completed")
        ledger.reverse_move(actor=actor, move=receipt.move, reason=reason)
        if (e := _entry(order.company_id, "production_receipt", receipt.pk)) is not None:
            reverse_entry(actor=actor, entry=e, reason=reason, entry_date=e.entry_date)
        rev = ProductionReceiptReversal.objects.unscoped().create(receipt=receipt, reason=reason, reversed_by=actor)
        order.status, order.good_quantity, order.rejected_quantity, order.conversion_cost = "in_progress", ZERO, ZERO, ZERO
        order.save(update_fields=["status", "good_quantity", "rejected_quantity", "conversion_cost", "updated_at"])
        audit.record(action="manufacturing.order.completion_reversed", actor=actor, obj=order, extra={"reason": reason})
    return rev
