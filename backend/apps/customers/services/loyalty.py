"""Loyalty points ledger. Entries are append-only and keyed by ``(company, source_type, source_id)``: the same key can
never post twice (an identical retry returns the original; a different payload under the same key is refused).
``balance`` on the account is a projection kept under a row lock in the same transaction as the entry."""

from __future__ import annotations

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.services import audit, rbac
from apps.customers.models import Customer, LoyaltyAccount, LoyaltyEntry

POST = "customers.loyalty.post"
SIGN = {"earn": 1, "redeem": -1, "expire": -1}  # adjust may go either way; reversal is made by reverse_entry


def _same(ex: LoyaltyEntry, account_id: int, points: int, kind: str) -> bool:
    return (ex.account_id, ex.points, ex.kind) == (account_id, points, kind)


def post_points(*, actor, customer: Customer, points: int, kind: str, source_type: str, source_id: str,
                memo: str = "") -> tuple[LoyaltyEntry, bool]:
    """Returns ``(entry, created)``; ``created`` is False for an identical replay of an earlier request."""
    rbac.require_company_perm(actor, POST, customer.company_id)
    return post_points_system(actor=actor, customer=customer, points=points, kind=kind, source_type=source_type, source_id=source_id, memo=memo)


def post_points_system(*, actor, customer: Customer, points: int, kind: str, source_type: str, source_id: str,
                       memo: str = "") -> tuple[LoyaltyEntry, bool]:
    """The same checks and the same key, without the permission test: for the system acting on a sale it has already
    accepted (the cashier who rang it up need not hold the loyalty permission)."""
    if kind not in {*SIGN, "adjust"}:
        raise ValidationFailure("Unknown entry kind.", code="bad_kind")
    if not isinstance(points, int) or isinstance(points, bool) or points == 0:
        raise ValidationFailure("Points must be a whole number other than zero.", code="bad_points")
    if kind in SIGN and (points > 0) != (SIGN[kind] > 0):
        raise ValidationFailure(f"A {kind} entry must be {'positive' if SIGN[kind] > 0 else 'negative'}.", code="wrong_sign")
    memo = (memo or "").strip()[:255]
    if kind == "adjust" and not memo:
        raise ValidationFailure("Explain a manual adjustment in the memo.", code="memo_required")
    source_type, source_id = (source_type or "").strip(), str(source_id or "").strip()
    if not source_type or not source_id:
        raise ValidationFailure("A source reference is required.", code="source_required")
    try:
        with transaction.atomic():
            account = LoyaltyAccount.objects.unscoped().select_for_update().get(customer=customer)
            return _post(actor, account, points, kind, source_type, source_id, memo, None)
    except IntegrityError as e:
        if "uniq_loyalty_source_key" in str(e):
            return _existing(customer.company_id, source_type, source_id, customer, points, kind), False
        raise


def _existing(company_id, source_type, source_id, customer, points, kind) -> LoyaltyEntry:
    ex = LoyaltyEntry.objects.unscoped().get(company_id=company_id, source_type=source_type, source_id=source_id)
    if not _same(ex, LoyaltyAccount.objects.unscoped().get(customer=customer).pk, points, kind):
        raise Conflict("This source reference was already used for a different entry.", code="idempotency_mismatch")
    return ex


def _post(actor, account: LoyaltyAccount, points, kind, source_type, source_id, memo, reverses):
    ex = LoyaltyEntry.objects.unscoped().filter(company_id=account.company_id, source_type=source_type,
                                                source_id=source_id).first()
    if ex is not None:
        if not _same(ex, account.pk, points, kind):
            raise Conflict("This source reference was already used for a different entry.", code="idempotency_mismatch")
        return ex, False
    new_balance = account.balance + points
    if new_balance < 0:
        raise Conflict(f"Not enough points: balance is {account.balance}.", code="insufficient_points",
                       extra={"balance": account.balance, "needed": -points})
    entry = LoyaltyEntry.objects.unscoped().create(
        company_id=account.company_id, account=account, kind=kind, points=points, balance_after=new_balance,
        source_type=source_type, source_id=source_id, memo=memo, reverses=reverses, created_by=actor)
    account.balance = new_balance
    account.save(update_fields=["balance", "updated_at"])
    audit.record(action="customers.loyalty.posted", actor=actor, obj=entry,
                 after={"kind": kind, "points": points, "balance_after": new_balance, "source": f"{source_type}:{source_id}"})
    return entry, True


def reverse_entry(*, actor, entry: LoyaltyEntry, reason: str) -> LoyaltyEntry:
    rbac.require_company_perm(actor, POST, entry.company_id)
    return reverse_entry_system(actor=actor, entry=entry, reason=reason)


def reverse_entry_system(*, actor, entry: LoyaltyEntry, reason: str) -> LoyaltyEntry:
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required to reverse an entry.", code="reason_required")
    if entry.reverses_id is not None:
        raise Conflict("A reversal cannot itself be reversed.", code="cannot_reverse_reversal")
    with transaction.atomic():
        account = LoyaltyAccount.objects.unscoped().select_for_update().get(pk=entry.account_id)
        if LoyaltyEntry.objects.unscoped().filter(reverses=entry).exists():
            raise Conflict("This entry has already been reversed.", code="already_reversed")
        rev, _ = _post(actor, account, -entry.points, "reversal", "loyalty_reversal", str(entry.pk), reason.strip(), entry)
        return rev


def verify_balances(company_id: int) -> list[dict]:
    """Accounts whose projected balance differs from the sum of their entries (should always be empty)."""
    sums = dict(LoyaltyEntry.objects.unscoped().filter(company_id=company_id).values_list("account_id").annotate(s=Sum("points")))
    return [{"account": a.pk, "balance": a.balance, "ledger": sums.get(a.pk, 0)}
            for a in LoyaltyAccount.objects.unscoped().filter(company_id=company_id) if a.balance != sums.get(a.pk, 0)]
