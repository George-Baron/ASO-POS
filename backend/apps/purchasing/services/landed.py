"""Landed cost: add freight, duty or clearing charges to goods already received.

The charge is spread over the receipt's lines (by value or by quantity). The part belonging to units still on hand raises
the cost of those units (and so the value of stock); the part belonging to units already sold or moved is booked to a cost
of sales account chosen on the document. One balanced journal entry is posted in the same transaction. A landed cost is
never edited; it can be reversed only while none of that stock has been sold or moved since.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.accounting.models import Account, JournalEntry
from apps.accounting.services.posting import JLine, post_entry, reverse_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, numbering, rbac
from apps.inventory.models import StockMove
from apps.inventory.services import costing
from apps.purchasing.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    GoodsReceiptReversal,
    LandedCost,
    LandedCostLayerChange,
    LandedCostLine,
    LandedCostReversal,
    PurchasingAccounts,
)
from apps.purchasing.models.landed import CHARGES, METHODS

CREATE, REVERSE = "purchasing.landed.create", "purchasing.landed.reverse"
FOUR = Decimal("0.0001")
ZERO = Decimal(0)
CHARGE_CODES, METHOD_CODES = {c for c, _ in CHARGES}, {m for m, _ in METHODS}


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def _amount(value) -> Decimal:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The amount must be a number.", code="bad_amount") from None
    if not d.is_finite() or d <= 0 or d != _q(d):
        raise ValidationFailure("The amount must be above zero, with at most 4 decimals.", code="bad_amount")
    return d


def _account(company: Company, a: Account | None, role: str, kinds: set[str] | None) -> Account:
    if a is None or a.company_id != company.pk:
        raise ValidationFailure(f"{role}: unknown account.", code="unknown_account")
    if kinds and a.type not in kinds:
        raise ValidationFailure(f"{role} must be a {' or '.join(sorted(kinds))} account.", code="account_type_mismatch")
    if not a.is_postable or not a.is_active:
        raise ValidationFailure(f"{role}: account {a.code} cannot be posted to.", code="account_not_postable")
    return a


def _allocate(lines: list[GoodsReceiptLine], amount: Decimal, method: str) -> list[Decimal]:
    base = [ln.quantity * ln.unit_cost if method == "value" else ln.quantity for ln in lines]
    total = sum(base, ZERO)
    if total <= 0:
        raise ValidationFailure("These lines have no value to spread the charge over. Spread it by quantity instead.", code="no_basis")
    out, given = [], ZERO
    for i, b in enumerate(base):
        share = _q(amount - given) if i == len(base) - 1 else _q(amount * b / total)
        out.append(share)
        given += share
    return out


def post_landed_cost(*, actor, company: Company, receipt: GoodsReceipt, client_key: str, charge_type: str, amount, method: str,
                     credit_account: Account | None, expense_account: Account | None = None, description: str = "",
                     entry_date: date | None = None) -> tuple[LandedCost, bool]:
    rbac.require_perm(actor, CREATE, company.pk, receipt.branch_id)
    if receipt.company_id != company.pk:
        raise ValidationFailure("Unknown receipt.", code="unknown_receipt")
    key = (client_key or "").strip()
    if not key:
        raise ValidationFailure("A client key is required.", code="client_key_required")
    if charge_type not in CHARGE_CODES:
        raise ValidationFailure("Choose what kind of charge this is.", code="bad_charge_type")
    if method not in METHOD_CODES:
        raise ValidationFailure("Choose how to spread the charge.", code="bad_method")
    amt = _amount(amount)
    description = (description or "").strip()[:300]
    if charge_type == "other" and not description:
        raise ValidationFailure("Describe the charge.", code="description_required")
    credit = _account(company, credit_account, "Credit account", {"liability", "asset"})
    expense = _account(company, expense_account, "Cost of sales account", {"expense"}) if expense_account is not None else None
    h = hashlib.sha256(json.dumps([receipt.pk, charge_type, str(amt), method, credit.pk, expense.pk if expense else None, description,
                                   str(entry_date)], separators=(",", ":")).encode()).hexdigest()
    if (ex := LandedCost.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
        return _replay(ex, h)
    accts = PurchasingAccounts.objects.unscoped().filter(company=company).first()
    if accts is None:
        raise Conflict("Set the purchasing accounts before adding landed cost.", code="purchasing_accounts_missing")
    try:
        with transaction.atomic():
            GoodsReceipt.objects.unscoped().select_for_update().get(pk=receipt.pk)  # one landed cost at a time per receipt
            if GoodsReceiptReversal.objects.unscoped().filter(receipt=receipt).exists():
                raise Conflict("This receipt has been reversed.", code="receipt_reversed")
            rlines = list(GoodsReceiptLine.objects.unscoped().filter(receipt=receipt).order_by("line_no"))
            shares = _allocate(rlines, amt, method)
            groups: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
            for ln, sh in zip(rlines, shares, strict=True):
                groups[(ln.variant_id, ln.batch_id)] += sh
            move = StockMove.objects.unscoped().get(company_id=company.pk, source_type="goods_receipt", source_id=str(receipt.pk), move_type="receipt")
            changes, inv_total, exp_total = [], ZERO, ZERO
            for (vid, bid), share in groups.items():
                for u in costing.uplift_layers(company_id=company.pk, receipt_id=receipt.pk, variant_id=vid, batch_id=bid, amount=share):
                    changes.append(u)
                    inv_total += u.inventory_value
                    exp_total += u.expensed_value
            if exp_total > 0 and expense is None:
                raise ValidationFailure("Part of this stock has already been sold or moved. Choose the cost of sales account for that part.", code="expense_account_required")
            lc = LandedCost.objects.unscoped().create(
                company=company, branch_id=receipt.branch_id, receipt=receipt, client_key=key, request_hash=h, charge_type=charge_type, description=description,
                method=method, amount=amt, credit_account=credit, expense_account=expense if exp_total > 0 else None, inventory_value=inv_total, expensed_value=exp_total,
                entry_date=entry_date or move.posted_at.date(), created_by=actor,
                reference=numbering.allocate(company=company, doc_type="landed_cost", branch=receipt.branch))
            LandedCostLine.objects.unscoped().bulk_create([LandedCostLine(landed_cost=lc, receipt_line=ln, allocated=sh) for ln, sh in zip(rlines, shares, strict=True)])
            LandedCostLayerChange.objects.unscoped().bulk_create([
                LandedCostLayerChange(landed_cost=lc, layer_id=u.layer_id, old_unit_cost=u.old_unit_cost, new_unit_cost=u.new_unit_cost, remaining_at_post=u.remaining)
                for u in changes])
            jl = []
            if inv_total > 0:
                jl.append(JLine(accts.inventory_id, debit=inv_total, description=lc.reference))
            if exp_total > 0:
                jl.append(JLine(expense.pk, debit=exp_total, description=lc.reference))
            jl.append(JLine(credit.pk, credit=amt, description=lc.reference))
            post_entry(actor=actor, company=company, branch=receipt.branch, entry_date=lc.entry_date, source_type="landed_cost", source_id=str(lc.pk),
                       memo=f"{lc.reference} on {receipt.reference}", lines=jl)
            audit.record(action="purchasing.landed_cost.posted", actor=actor, obj=lc,
                         after={"reference": lc.reference, "receipt": receipt.reference, "amount": str(amt), "to_stock": str(inv_total), "expensed": str(exp_total)})
    except IntegrityError:
        if (ex := LandedCost.objects.unscoped().filter(company=company, client_key=key).first()) is not None:
            return _replay(ex, h)
        raise
    return lc, True


def _replay(lc: LandedCost, h: str) -> tuple[LandedCost, bool]:
    if lc.request_hash != h:
        raise Conflict("That client key was already used for a different landed cost.", code="key_reused")
    return lc, False


def reverse_landed_cost(*, actor, landed_cost: LandedCost, reason: str) -> LandedCostReversal:
    rbac.require_perm(actor, REVERSE, landed_cost.company_id, landed_cost.branch_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailure("A reason is required to reverse a landed cost.", code="reason_required")
    with transaction.atomic():
        LandedCost.objects.unscoped().select_for_update().get(pk=landed_cost.pk)
        if LandedCostReversal.objects.unscoped().filter(landed_cost=landed_cost).exists():
            raise Conflict("This landed cost has already been reversed.", code="already_reversed")
        for ch in LandedCostLayerChange.objects.unscoped().filter(landed_cost=landed_cost).order_by("layer_id"):
            costing.restore_layer(layer_id=ch.layer_id, old_unit_cost=ch.old_unit_cost, new_unit_cost=ch.new_unit_cost, remaining_at_post=ch.remaining_at_post)
        entry = JournalEntry.objects.unscoped().filter(company_id=landed_cost.company_id, source_type="landed_cost", source_id=str(landed_cost.pk)).first()
        if entry is not None:
            reverse_entry(actor=actor, entry=entry, reason=reason, entry_date=entry.entry_date)
        rev = LandedCostReversal.objects.unscoped().create(landed_cost=landed_cost, reason=reason, reversed_by=actor)
        audit.record(action="purchasing.landed_cost.reversed", actor=actor, obj=landed_cost, extra={"reason": reason})
    return rev
