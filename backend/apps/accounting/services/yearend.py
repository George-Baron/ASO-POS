"""Year-end close: move the year's income and expense balances into a retained earnings (equity) account.

One journal entry dated the last day of the year zeroes every income and expense account for the range and puts the net result in
the account the user picks (profit credits it, loss debits it). The period holding that date must be open. It is undone like any
entry, by reversing it; a second close of the same range is refused while a live one exists.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction

from apps.accounting.models import Account, JournalEntry
from apps.accounting.selectors import statements
from apps.accounting.services.posting import JLine, post_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac

MANAGE = "accounting.period.manage"
ZERO = Decimal(0)


def close_year(*, actor, company: Company, start: date, end: date, retained_earnings: Account) -> JournalEntry:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    if end < start:
        raise ValidationFailure("The year cannot end before it starts.", code="bad_dates")
    if (end - start).days > 400:
        raise ValidationFailure("A fiscal year is at most about 12 months.", code="range_too_long")
    ra = retained_earnings
    if ra.company_id != company.pk or ra.type != "equity" or not ra.is_postable or not ra.is_active:
        raise ValidationFailure("Pick an active, postable equity account of this company for retained earnings.", code="bad_retained_account")
    with transaction.atomic():
        Company.objects.unscoped().select_for_update().get(pk=company.pk)
        live = JournalEntry.objects.unscoped().filter(company=company, source_type=statements.CLOSING, reversal__isnull=True,
                                                      reverses__isnull=True, entry_date__gte=start, entry_date__lte=end)
        if live.exists():
            raise Conflict("This year is already closed. Reverse the closing entry first to close it again.", code="already_closed")
        lines, net = [], ZERO  # net: profit positive
        for r in statements.closing_balances(company.pk, start, end):
            bal = r["credit"] - r["debit"]  # income positive, expense negative
            if bal == 0:
                continue
            net += bal
            lines.append(JLine(r["account_id"], debit=bal, description="Year-end close") if bal > 0 else JLine(r["account_id"], credit=-bal, description="Year-end close"))
        if not lines:
            raise ValidationFailure("There is no income or expense in that range to close.", code="nothing_to_close")
        if net > 0:
            lines.append(JLine(ra.pk, credit=net, description="Net profit for the year"))
        elif net < 0:
            lines.append(JLine(ra.pk, debit=-net, description="Net loss for the year"))
        n = JournalEntry.objects.unscoped().filter(company=company, source_type=statements.CLOSING, entry_date__gte=start, entry_date__lte=end).count() + 1
        entry = post_entry(actor=actor, company=company, branch=None, entry_date=end, source_type=statements.CLOSING, source_id=f"{start}_{end}_{n}",
                           memo=f"Year-end close {start} to {end}", lines=lines)
        audit.record(action="accounting.year_closed", actor=actor, obj=entry, extra={"start": str(start), "end": str(end), "net": str(net), "retained": ra.code})
    return entry
