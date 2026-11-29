"""Document numbering (architecture §4.4).

``allocate`` must run inside the same transaction as the document it numbers: the counter row is
locked ``FOR UPDATE`` and incremented, so concurrent callers get unique, consecutive numbers and a
rolled-back document leaves no gap.
"""

from __future__ import annotations

from datetime import date

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.models import Branch, Company, NumberSequence

DEFAULT_PREFIXES = {"journal": "JNL", "stock_adjustment": "ADJ", "stock_move": "STK", "stock_transfer": "TRF", "branch_transfer": "BTR", "cycle_count": "CNT", "approval": "APR", "invoice": "INV", "sales_order": "SO", "quotation": "QUO", "customer_receipt": "RCT", "web_order": "WEB", "pick_list": "PCK", "purchase_order": "PO", "goods_receipt": "GRN", "landed_cost": "LC", "production_order": "MO", "pay_run": "PAY-R", "sale_return": "RET", "sale_void": "VOID", "supplier_bill": "BILL", "supplier_payment": "PAY"}


def _period_key(reset: str, on: date) -> str:
    if reset == NumberSequence.RESET_YEARLY:
        return f"{on.year:04d}"
    if reset == NumberSequence.RESET_MONTHLY:
        return f"{on.year:04d}-{on.month:02d}"
    return ""


def _template(company_id: int, branch_id: int | None, doc_type: str) -> tuple[str, int, str]:
    prev = (
        NumberSequence.objects.unscoped()
        .filter(company_id=company_id, branch_id=branch_id, doc_type=doc_type)
        .order_by("-id")
        .first()
    )
    if prev:
        return prev.prefix, prev.padding, prev.reset
    return DEFAULT_PREFIXES.get(doc_type, doc_type.upper()[:6]), 5, NumberSequence.RESET_YEARLY


def allocate(
    *, company: Company, doc_type: str, branch: Branch | None = None, on: date | None = None
) -> str:
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("numbering.allocate must be called inside the document's transaction")
    on = on or timezone.localdate()
    branch_id = branch.pk if branch else None
    prefix, padding, reset = _template(company.pk, branch_id, doc_type)
    period = _period_key(reset, on)
    lookup = {"company_id": company.pk, "branch_id": branch_id, "doc_type": doc_type, "period": period}
    qs = NumberSequence.objects.unscoped().select_for_update()
    seq = qs.filter(**lookup).first()
    if seq is None:
        try:
            with transaction.atomic():  # savepoint: a concurrent creator may win the unique constraint
                NumberSequence.objects.unscoped().create(
                    **lookup, prefix=prefix, padding=padding, reset=reset, next_value=1
                )
        except IntegrityError:
            pass
        seq = qs.get(**lookup)
    value = seq.next_value
    seq.next_value = value + 1
    seq.save(update_fields=["next_value", "updated_at"])
    parts = [seq.prefix] + ([period] if period else []) + [f"{value:0{seq.padding}d}"]
    return "/".join(parts)
