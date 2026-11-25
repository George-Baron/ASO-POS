"""Stock adjustments through the workflow service (doc 16 step 6).

draft -> submitted -> pending_approval -> approved (by the approval engine) -> processing -> completed.
Nothing touches stock until ``post_adjustment`` runs on an approved document; it then writes one adjustment move and
one balanced journal entry (value gained or lost against the company's adjustment account) in a single transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum

from apps.accounting.models import Account
from apps.accounting.services.posting import JLine, post_entry
from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import audit, numbering, rbac, workflow
from apps.inventory.models import (
    InventoryAccounts,
    StockAdjustment,
    StockAdjustmentLine,
    StockMoveLine,
    StockQuant,
)
from apps.inventory.models.adjustments import REASONS
from apps.inventory.services import ledger

FOUR = Decimal("0.0001")
ZERO = Decimal(0)
VIEW, CREATE, POST, SETUP = ("inventory.adjustment.view", "inventory.adjustment.create", "inventory.adjustment.post",
                             "inventory.setup.manage")
REASON_CODES = {r for r, _ in REASONS}
MAX_LINES = 500


@dataclass(frozen=True)
class AdjLineIn:
    variant_id: int
    location_id: int
    quantity_delta: Decimal  # + found, - lost
    unit_cost: Decimal | None = None  # required for gains, not allowed for losses (the ledger sets it)
    batch_id: int | None = None


def _dec(value, label: str, code: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"{label} must be a number.", code=code) from None
    if not d.is_finite() or d != d.quantize(FOUR, rounding=ROUND_HALF_UP):
        raise ValidationFailure(f"{label} can have at most 4 decimals.", code=code)
    return d


def set_inventory_accounts(*, actor, company: Company, inventory: Account, adjustment: Account) -> InventoryAccounts:
    rbac.require_perm(actor, SETUP, company.pk)
    for role, a, kind in (("inventory", inventory, "asset"), ("adjustment", adjustment, "expense")):
        if a.company_id != company.pk:
            raise ValidationFailure(f"{role}: account belongs to a different company.", code="account_company_mismatch")
        if a.type != kind:
            raise ValidationFailure(f"{role} must be a {kind} account.", code="account_type_mismatch")
        if not a.is_postable or not a.is_active:
            raise ValidationFailure(f"{role}: account {a.code} cannot be posted to.", code="account_not_postable")
    with transaction.atomic():
        row = InventoryAccounts.objects.unscoped().filter(company=company).first()
        before = audit.snapshot(row) if row else None
        row = row or InventoryAccounts(company=company)
        row.inventory, row.adjustment = inventory, adjustment
        row.save()
        audit.record(action="inventory.accounts.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row


def inventory_accounts_view(*, company_id: int) -> dict:
    row = InventoryAccounts.objects.unscoped().filter(company_id=company_id).select_related("inventory", "adjustment").first()
    out = {}
    for role, typ in (("inventory", "asset"), ("adjustment", "expense")):
        a = getattr(row, role) if row else None
        options = Account.objects.unscoped().filter(company_id=company_id, type=typ, is_postable=True, is_active=True).order_by("code")[:500]
        out[role] = {"type": typ, "account": None if a is None else {"id": a.pk, "code": a.code, "name": a.name},
                     "options": [{"id": o.pk, "code": o.code, "name": o.name} for o in options]}
    return {"company": company_id, "complete": row is not None, "roles": out}


def set_inventory_accounts_by_id(*, actor, company: Company, inventory_id: int, adjustment_id: int) -> InventoryAccounts:
    rbac.require_perm(actor, SETUP, company.pk)
    found = {a.pk: a for a in Account.objects.for_user(actor).filter(company=company, pk__in={inventory_id, adjustment_id})}
    if inventory_id not in found or adjustment_id not in found:
        raise ValidationFailure("Unknown account.", code="unknown_account")
    return set_inventory_accounts(actor=actor, company=company, inventory=found[inventory_id], adjustment=found[adjustment_id])


def _clean(company: Company, branch: Branch, lines: list[AdjLineIn]) -> list[AdjLineIn]:
    if not lines:
        raise ValidationFailure("An adjustment needs at least one line.", code="no_lines")
    if len(lines) > MAX_LINES:
        raise ValidationFailure(f"At most {MAX_LINES} lines per adjustment.", code="too_many_lines")
    rules = catalog_sel.stock_rules({ln.variant_id for ln in lines})
    locs = {x.pk: x for x in StockLocation.objects.unscoped().filter(pk__in={ln.location_id for ln in lines})}
    out = []
    for i, ln in enumerate(lines, 1):
        n = f"Line {i}: "
        delta = _dec(ln.quantity_delta, n + "quantity", "bad_quantity")
        if delta == 0:
            raise ValidationFailure(n + "the change cannot be zero.", code="bad_quantity")
        cost = None
        if delta > 0:
            if ln.unit_cost is None:
                raise ValidationFailure(n + "a unit cost is required for found stock.", code="unit_cost_required")
            cost = _dec(ln.unit_cost, n + "unit cost", "bad_unit_cost")
            if cost < 0:
                raise ValidationFailure(n + "unit cost cannot be negative.", code="bad_unit_cost")
        elif ln.unit_cost is not None:
            raise ValidationFailure(n + "cost is set by the ledger for stock taken out.", code="cost_not_allowed")
        r = rules.get(ln.variant_id)
        if r is None or r.company_id != company.pk:
            raise ValidationFailure(n + "unknown product variant.", code="unknown_variant")
        loc = locs.get(ln.location_id)
        if loc is None or loc.company_id != company.pk:
            raise ValidationFailure(n + "location belongs to a different company.", code="location_company_mismatch")
        if loc.branch_id != branch.pk:
            raise ValidationFailure(n + f"location {loc.code} is not in this branch.", code="location_branch_mismatch")
        out.append(AdjLineIn(ln.variant_id, ln.location_id, delta, cost, ln.batch_id))
    return out


def _estimate(branch_id: int, lines) -> Decimal:
    """Value the approval is asked about: gains at their stated cost, losses at the branch's average cost."""
    total = ZERO
    for ln in lines:
        d = Decimal(ln.quantity_delta)
        if d > 0:
            total += d * Decimal(ln.unit_cost or 0)
            continue
        on_hand = StockQuant.objects.unscoped().filter(branch_id=branch_id, variant_id=ln.variant_id).aggregate(
            q=Sum("quantity"))["q"] or ZERO
        if on_hand > 0:
            total += -d * ledger.stock_value(branch_id, ln.variant_id) / on_hand
    return total.quantize(FOUR, rounding=ROUND_HALF_UP)


def create_adjustment(*, actor, company: Company, branch: Branch, reason_code: str, memo: str = "",
                      lines: list[AdjLineIn]) -> StockAdjustment:
    rbac.require_perm(actor, CREATE, company.pk, branch.pk)
    if branch.company_id != company.pk:
        raise ValidationFailure("Branch does not belong to the company.", code="company_mismatch")
    if reason_code not in REASON_CODES:
        raise ValidationFailure("Choose a reason for the adjustment.", code="bad_reason")
    memo = (memo or "").strip()[:500]
    if reason_code == "other" and not memo:
        raise ValidationFailure("Explain the adjustment in the memo.", code="memo_required")
    lines = _clean(company, branch, lines)
    with transaction.atomic():
        adjustment = StockAdjustment.objects.unscoped().create(
            company=company, branch=branch, reference=numbering.allocate(company=company, doc_type="stock_adjustment", branch=branch),
            reason_code=reason_code, memo=memo, created_by=actor, estimated_value=_estimate(branch.pk, lines))
        StockAdjustmentLine.objects.unscoped().bulk_create([
            StockAdjustmentLine(adjustment=adjustment, line_no=i, variant_id=ln.variant_id, location_id=ln.location_id,
                                batch_id=ln.batch_id, quantity_delta=ln.quantity_delta, unit_cost=ln.unit_cost)
            for i, ln in enumerate(lines, 1)])
        audit.record(action="inventory.adjustment.created", actor=actor, obj=adjustment,
                     after={"reference": adjustment.reference, "reason": reason_code, "lines": len(lines),
                            "estimated_value": str(adjustment.estimated_value)})
    return adjustment


def _lines(adjustment: StockAdjustment) -> list[StockAdjustmentLine]:
    return list(StockAdjustmentLine.objects.unscoped().filter(adjustment=adjustment).order_by("line_no"))


def submit_adjustment(*, actor, adjustment: StockAdjustment):
    """Send for approval. Fails closed with ``no_approval_policy`` when no policy covers the value."""
    rbac.require_perm(actor, CREATE, adjustment.company_id, adjustment.branch_id)
    lines = _lines(adjustment)
    value = _estimate(adjustment.branch_id, lines)
    if value != adjustment.estimated_value:
        adjustment.estimated_value = value
        adjustment.save(update_fields=["estimated_value"])
    return workflow.request_approval(adjustment, actor=actor, amount=value,
                                     summary=f"Stock adjustment {adjustment.reference}: {adjustment.get_reason_code_display()}")


def cancel_adjustment(*, actor, adjustment: StockAdjustment, reason: str) -> None:
    rbac.require_perm(actor, CREATE, adjustment.company_id, adjustment.branch_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to cancel.", code="reason_required")
    workflow.transition(adjustment, "cancelled", actor=actor, reason=reason.strip())


def post_adjustment(*, actor, adjustment: StockAdjustment, entry_date: date | None = None) -> StockAdjustment:
    """Apply an approved adjustment to stock and the ledger, atomically."""
    rbac.require_perm(actor, POST, adjustment.company_id, adjustment.branch_id)
    if adjustment.status != "approved":
        raise Conflict(f"Only an approved adjustment can be posted; this one is {adjustment.status}.", code="not_approved")
    company = Company.objects.unscoped().get(pk=adjustment.company_id)
    branch = Branch.objects.unscoped().get(pk=adjustment.branch_id)
    accts = InventoryAccounts.objects.unscoped().filter(company=company).first()
    if accts is None:
        raise Conflict("Set the inventory adjustment accounts before posting adjustments.", code="inventory_accounts_missing")
    with transaction.atomic():
        workflow.transition(adjustment, "processing", actor=actor)  # locks the row; a concurrent post fails here
        lines = _lines(adjustment)
        move = ledger.post_move(
            actor=actor, company=company, branch=branch, move_type="adjustment", source_type="stock_adjustment",
            source_id=str(adjustment.pk), memo=adjustment.reference,
            lines=[ledger.Line(variant_id=ln.variant_id, quantity=abs(ln.quantity_delta),
                               from_location_id=ln.location_id if ln.quantity_delta < 0 else None,
                               to_location_id=ln.location_id if ln.quantity_delta > 0 else None,
                               unit_cost=ln.unit_cost if ln.quantity_delta > 0 else None, batch_id=ln.batch_id)
                   for ln in lines])
        value = {ml.line_no: ml.cost_amount for ml in StockMoveLine.objects.unscoped().filter(move=move)}
        net = sum((value[i] if ln.quantity_delta > 0 else -value[i] for i, ln in enumerate(lines, 1)), ZERO)
        if net != 0:
            gain = net > 0
            post_entry(actor=actor, company=company, branch=branch, entry_date=entry_date or move.posted_at.date(),
                       source_type="stock_adjustment", source_id=str(adjustment.pk), memo=adjustment.reference,
                       lines=[JLine(accts.inventory_id if gain else accts.adjustment_id, debit=abs(net), description=adjustment.reference),
                              JLine(accts.adjustment_id if gain else accts.inventory_id, credit=abs(net), description=adjustment.reference)])
        workflow.transition(adjustment, "completed", actor=actor)
        audit.record(action="inventory.adjustment.posted", actor=actor, obj=adjustment,
                     extra={"move": move.reference, "net_value": str(net)})
    adjustment.refresh_from_db()
    return adjustment
