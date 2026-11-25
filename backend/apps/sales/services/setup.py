"""Terminals and the account mapping sales post to."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction

from apps.accounting.models import Account
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company, NumberSequence, StockLocation, User
from apps.core.services import audit, rbac
from apps.sales.models import PostingAccounts, SalesSettings, Terminal

ROLES = {"cash": "asset", "bank": "asset", "revenue": "income", "vat_payable": "liability", "cogs": "expense",
         "inventory": "asset"}


def receipt_doc_type(terminal: Terminal) -> str:
    return f"receipt:{terminal.code}"


def create_terminal(*, actor: User, company: Company, branch: Branch, stock_location: StockLocation, code: str,
                    name: str) -> Terminal:
    rbac.require_perm(actor, "sales.terminal.manage", company.pk, branch.pk)
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code or not name:
        raise ValidationFailure("A terminal needs a code and a name.", code="name_required")
    if branch.company_id != company.pk or stock_location.company_id != company.pk:
        raise ValidationFailure("Branch and location must belong to the company.", code="company_mismatch")
    if stock_location.branch_id != branch.pk:
        raise ValidationFailure("The stock location must be in the terminal's branch.", code="location_branch_mismatch")
    try:
        with transaction.atomic():
            t = Terminal.objects.unscoped().create(company=company, branch=branch, stock_location=stock_location,
                                                   code=code, name=name)
            # receipt numbers: <TERMINAL>/000001, never reset, one counter per terminal
            NumberSequence.objects.unscoped().create(company=company, branch=branch, doc_type=receipt_doc_type(t),
                                                     period="", prefix=code, padding=6,
                                                     reset=NumberSequence.RESET_NEVER, next_value=1)
            audit.record(action="sales.terminal.create", actor=actor, obj=t, after=audit.snapshot(t))
    except IntegrityError as e:
        raise Conflict("A terminal with that code already exists.", code="duplicate_code") from e
    return t


def set_posting_accounts(*, actor: User, company: Company, **accounts: Account) -> PostingAccounts:
    rbac.require_perm(actor, "sales.setup.manage", company.pk)
    if set(accounts) != set(ROLES):
        raise ValidationFailure(f"Provide all of: {', '.join(ROLES)}.", code="accounts_incomplete")
    for role, acct in accounts.items():
        if acct.company_id != company.pk:
            raise ValidationFailure(f"{role}: account belongs to a different company.", code="account_company_mismatch")
        if acct.type != ROLES[role]:
            raise ValidationFailure(f"{role} must be a {ROLES[role]} account.", code="account_type_mismatch")
        if not acct.is_postable or not acct.is_active:
            raise ValidationFailure(f"{role}: account {acct.code} cannot be posted to.", code="account_not_postable")
    with transaction.atomic():
        row = PostingAccounts.objects.unscoped().filter(company=company).first()
        before = audit.snapshot(row) if row else None
        if row is None:
            row = PostingAccounts(company=company)
        for k, v in accounts.items():
            setattr(row, k, v)
        row.save()
        audit.record(action="sales.posting_accounts.set", actor=actor, obj=row, before=before, after=audit.snapshot(row))
    return row


def posting_accounts_view(*, company_id: int) -> dict:
    """Each posting role with the chosen account (or None), plus the account type that role needs."""
    row = PostingAccounts.objects.unscoped().filter(company_id=company_id).select_related(*ROLES).first()
    out = {}
    for role, typ in ROLES.items():
        a = getattr(row, role) if row else None
        options = Account.objects.unscoped().filter(company_id=company_id, type=typ, is_postable=True, is_active=True).order_by("code")[:500]
        out[role] = {"type": typ, "account": None if a is None else {"id": a.pk, "code": a.code, "name": a.name},
                     "options": [{"id": o.pk, "code": o.code, "name": o.name} for o in options]}
    return {"company": company_id, "complete": row is not None, "roles": out}


def set_posting_accounts_by_id(*, actor: User, company: Company, account_ids: dict) -> PostingAccounts:
    """Same as ``set_posting_accounts`` but takes account ids (what the screen sends); unknown ids are refused."""
    rbac.require_perm(actor, "sales.setup.manage", company.pk)
    if set(account_ids) != set(ROLES):
        raise ValidationFailure(f"Provide all of: {', '.join(ROLES)}.", code="accounts_incomplete")
    found = {a.pk: a for a in Account.objects.for_user(actor).filter(company=company, pk__in=set(account_ids.values()))}
    accts = {}
    for role, pk in account_ids.items():
        if pk not in found:
            raise ValidationFailure(f"{role}: unknown account.", code="unknown_account")
        accts[role] = found[pk]
    return set_posting_accounts(actor=actor, company=company, **accts)


def set_max_discount(*, actor: User, company: Company, percent) -> SalesSettings:
    """The most a cashier may take off one line, as a percent. 0 switches discounts off."""
    rbac.require_perm(actor, "sales.setup.manage", company.pk)
    try:
        d = Decimal(str(percent))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The discount limit must be a number.", code="bad_discount") from None
    if not d.is_finite() or not (0 <= d <= 100) or d != d.quantize(Decimal("0.0001")):
        raise ValidationFailure("The discount limit must be between 0 and 100, with at most 4 decimals.", code="bad_discount")
    with transaction.atomic():
        row = SalesSettings.objects.unscoped().select_for_update().filter(company=company).first()
        before = None if row is None else str(row.max_discount_percent)
        if row is None:
            row = SalesSettings(company=company)
        row.max_discount_percent = d
        row.save()
        audit.record(action="sales.settings.discount_limit", actor=actor, obj=row, before={"max_discount_percent": before}, after={"max_discount_percent": str(d)})
    return row


def set_vat(*, actor: User, company: Company, enabled: bool, rate) -> SalesSettings:
    """Switch VAT on or off and set its rate in percent. The rate is the company's to confirm with its accountant."""
    rbac.require_perm(actor, "sales.setup.manage", company.pk)
    try:
        d = Decimal(str(rate))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The VAT rate must be a number.", code="bad_vat_rate") from None
    if not d.is_finite() or not (0 <= d <= 100) or d != d.quantize(Decimal("0.0001")):
        raise ValidationFailure("The VAT rate must be between 0 and 100, with at most 4 decimals.", code="bad_vat_rate")
    with transaction.atomic():
        row = SalesSettings.objects.unscoped().select_for_update().filter(company=company).first() or SalesSettings(company=company)
        before = {"vat_enabled": row.vat_enabled, "vat_rate": str(row.vat_rate)}
        row.vat_enabled, row.vat_rate = bool(enabled), d
        row.save()
        audit.record(action="sales.settings.vat", actor=actor, obj=row, before=before, after={"vat_enabled": row.vat_enabled, "vat_rate": str(d)})
    return row


def set_receipt_text(*, actor: User, company: Company, header: str, footer: str) -> SalesSettings:
    """The two free-text blocks printed on every till receipt. Either may be empty."""
    rbac.require_perm(actor, "sales.setup.manage", company.pk)
    header, footer = (header or "").strip(), (footer or "").strip()
    if len(header) > 300 or len(footer) > 300:
        raise ValidationFailure("Receipt header and footer can be at most 300 characters each.", code="receipt_text_too_long")
    with transaction.atomic():
        row = SalesSettings.objects.unscoped().select_for_update().filter(company=company).first() or SalesSettings(company=company)
        before = {"header": row.receipt_header, "footer": row.receipt_footer}
        row.receipt_header, row.receipt_footer = header, footer
        row.save()
        audit.record(action="sales.settings.receipt_text", actor=actor, obj=row, before=before, after={"header": header, "footer": footer})
    return row
