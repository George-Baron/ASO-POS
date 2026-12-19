"""Tax rule sets. Nothing is built in: the company types each rate with an effective date and where it came from, and a different person reviews it.
A reviewed rule is never edited; a change is a new version with a later effective date. Posting that needs a rule is blocked until a reviewed one applies."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.accounting.models import Account, TaxRuleSet
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac

VIEW, MANAGE, REVIEW = "accounting.taxrule.view", "accounting.taxrule.manage", "accounting.taxrule.review"
FOUR = Decimal("0.0001")


def _rate(v) -> Decimal:
    try:
        r = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The rate must be a number.", code="bad_number") from None
    if not r.is_finite() or r < 0 or r > 100 or r != r.quantize(FOUR):
        raise ValidationFailure("The rate must be from 0 to 100, with at most 4 decimals.", code="bad_rate")
    return r


def _account(company: Company, account_id):
    if account_id in (None, ""):
        return None
    a = Account.objects.unscoped().filter(pk=account_id, company=company).first()
    if a is None or a.type != "liability" or not a.is_postable or not a.is_active:
        raise ValidationFailure("The tax account must be an active liability account of this company.", code="bad_account")
    return a


def create_rule(*, actor, company: Company, kind: str, name: str, rate_percent, effective_from: date, source_note: str, account_id=None) -> TaxRuleSet:
    rbac.require_perm(actor, MANAGE, company.pk)
    if kind not in {k for k, _ in TaxRuleSet.KINDS}:
        raise ValidationFailure("Unknown kind of tax.", code="bad_kind")
    name, note = (name or "").strip()[:120], (source_note or "").strip()[:500]
    if not name:
        raise ValidationFailure("Give the rule a name.", code="name_required")
    if not note:
        raise ValidationFailure("Say where this rate came from (your accountant, a circular, a date).", code="source_required")
    acct = _account(company, account_id)
    if kind in ("wht", "vat") and acct is None:
        raise ValidationFailure("Pick the liability account this tax is booked to.", code="account_required")
    with transaction.atomic():
        if TaxRuleSet.objects.unscoped().filter(company=company, kind=kind, name=name, effective_from=effective_from).exists():
            raise Conflict("A rule with this name and effective date already exists. Change the date to make a new version.", code="rule_exists")
        r = TaxRuleSet.objects.unscoped().create(company=company, kind=kind, name=name, rate_percent=_rate(rate_percent), effective_from=effective_from,
                                                 source_note=note, account=acct, created_by=actor)
        audit.record(action="accounting.taxrule.created", actor=actor, obj=r, after={"kind": kind, "name": name, "rate": str(r.rate_percent), "from": str(effective_from)})
    return r


def update_draft(*, actor, rule: TaxRuleSet, **fields) -> TaxRuleSet:
    rbac.require_perm(actor, MANAGE, rule.company_id)
    with transaction.atomic():
        r = TaxRuleSet.objects.unscoped().select_for_update().get(pk=rule.pk)
        if r.status != "draft":
            raise Conflict("A reviewed rule is never edited. Add a new version with a later effective date.", code="rule_locked")
        if "rate_percent" in fields:
            r.rate_percent = _rate(fields["rate_percent"])
        if "effective_from" in fields:
            r.effective_from = fields["effective_from"]
        if "source_note" in fields:
            if not (fields["source_note"] or "").strip():
                raise ValidationFailure("Say where this rate came from.", code="source_required")
            r.source_note = fields["source_note"].strip()[:500]
        if "account_id" in fields:
            r.account = _account(Company.objects.unscoped().get(pk=r.company_id), fields["account_id"])
        r.save()
        audit.record(action="accounting.taxrule.updated", actor=actor, obj=r, after={"rate": str(r.rate_percent)})
    return r


def review(*, actor, rule: TaxRuleSet) -> TaxRuleSet:
    rbac.require_perm(actor, REVIEW, rule.company_id)
    with transaction.atomic():
        r = TaxRuleSet.objects.unscoped().select_for_update().get(pk=rule.pk)
        if r.created_by_id == actor.pk:
            raise Conflict("A different person must review a rule you typed in.", code="same_person")
        if r.status != "draft":
            raise Conflict("This rule is already reviewed.", code="already_reviewed")
        r.status, r.reviewed_by, r.reviewed_at = "reviewed", actor, timezone.now()
        r.save()
        audit.record(action="accounting.taxrule.reviewed", actor=actor, obj=r, after={"rate": str(r.rate_percent), "from": str(r.effective_from)})
    return r


def active_rule(company_id: int, kind: str, name: str, on: date) -> TaxRuleSet:
    """The reviewed version of this rule in force on that date. None in force blocks the posting that needs it (fail closed)."""
    r = TaxRuleSet.objects.unscoped().filter(company_id=company_id, kind=kind, name=name, status="reviewed", effective_from__lte=on).order_by("-effective_from").first()
    if r is None:
        raise Conflict(f"There is no reviewed {name} rule in force on {on}. Type it in and have a different person review it first.", code="no_reviewed_rule")
    return r


def rules_for(actor, company_id: int):
    rbac.require_perm(actor, VIEW, company_id)
    return TaxRuleSet.objects.unscoped().filter(company_id=company_id).select_related("account").order_by("kind", "name", "-effective_from")
