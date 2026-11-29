"""Payroll rule sets. Nothing here knows a rate: the company types them in, a second person reviews them, and a reviewed set never changes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac
from apps.payroll.models import PayComponent, PayrollRuleSet, TaxBand
from apps.payroll.services.common import HUNDRED, ZERO, account, num

MANAGE, REVIEW = "payroll.rules.manage", "payroll.rules.review"
EARN_CALCS, OTHER_CALCS = {"fixed", "percent_of_basic"}, {"fixed", "percent_of_basic", "percent_of_pensionable", "percent_of_gross"}


@dataclass(frozen=True)
class CompIn:
    code: str
    name: str
    kind: str
    calc: str
    rate: str = "0"
    amount: str = "0"
    taxable: bool = False
    pensionable: bool = False
    reduces_taxable: bool = False
    expense_account_id: int | None = None
    liability_account_id: int | None = None


@dataclass(frozen=True)
class BandIn:
    lower: str
    upper: str | None
    rate: str


def _components(company_id: int, items: list[CompIn]) -> list[dict]:
    seen, out = set(), []
    for c in items:
        code, name = (c.code or "").strip().upper(), (c.name or "").strip()
        if not code or not name:
            raise ValidationFailure("Every component needs a code and a name.", code="name_required")
        if code in seen or code == "BASIC":
            raise ValidationFailure(f"Component code {code} is used twice or reserved.", code="duplicate_component")
        seen.add(code)
        if c.kind not in ("earning", "deduction", "employer"):
            raise ValidationFailure(f"{code}: choose earning, deduction or employer cost.", code="bad_kind")
        if c.calc not in (EARN_CALCS if c.kind == "earning" else OTHER_CALCS):
            raise ValidationFailure(f"{code}: that way of working it out does not suit this kind of component.", code="bad_calc")
        rate = num(c.rate, f"{code} rate", high=HUNDRED)
        amount = num(c.amount, f"{code} amount")
        if c.calc != "fixed" and rate == 0:
            raise ValidationFailure(f"{code}: enter the percentage.", code="rate_required")
        exp = account(company_id, c.expense_account_id, f"{code} expense account", {"expense"}) if c.kind in ("earning", "employer") else None
        liab = account(company_id, c.liability_account_id, f"{code} liability account", {"liability"}) if c.kind in ("deduction", "employer") else None
        out.append(dict(code=code, name=name, kind=c.kind, calc=c.calc, rate=rate, amount=amount, taxable=c.taxable if c.kind == "earning" else False,
                        pensionable=c.pensionable if c.kind == "earning" else False, reduces_taxable=c.reduces_taxable if c.kind == "deduction" else False,
                        expense_account=exp, liability_account=liab))
    return out


def _bands(items: list[BandIn]) -> list[dict]:
    out, prev_upper = [], ZERO
    for i, b in enumerate(items, 1):
        lower = num(b.lower, f"Band {i} start")
        upper = None if b.upper in (None, "") else num(b.upper, f"Band {i} end")
        if lower != prev_upper:
            raise ValidationFailure(f"Band {i} must start where band {i - 1} ends (the first starts at 0).", code="bands_not_contiguous")
        if upper is not None and upper <= lower:
            raise ValidationFailure(f"Band {i}: the end must be above the start.", code="bad_band")
        if upper is None and i != len(items):
            raise ValidationFailure("Only the last band can have no upper limit.", code="bad_band")
        out.append(dict(lower=lower, upper=upper, rate=num(b.rate, f"Band {i} rate", high=HUNDRED)))
        prev_upper = upper if upper is not None else prev_upper
    return out


def _fill(company: Company, rs: PayrollRuleSet, *, basic_account_id, components, bands):
    cs, bs = _components(company.pk, components), _bands(bands)
    PayComponent.objects.unscoped().filter(rule_set=rs).delete()
    TaxBand.objects.unscoped().filter(rule_set=rs).delete()
    PayComponent.objects.unscoped().bulk_create([PayComponent(rule_set=rs, **c) for c in cs])
    TaxBand.objects.unscoped().bulk_create([TaxBand(rule_set=rs, **b) for b in bs])


def create_rule_set(*, actor, company: Company, name: str, valid_from: date, valid_to: date | None, basic_account_id: int, basic_taxable=True, basic_pensionable=True,
                    annual_fixed_relief="0", annual_relief_percent="0", source_note="", components: list[CompIn] | None = None, bands: list[BandIn] | None = None) -> PayrollRuleSet:
    rbac.require_perm(actor, MANAGE, company.pk)
    name = (name or "").strip()
    if not name:
        raise ValidationFailure("A rule set needs a name.", code="name_required")
    if valid_to is not None and valid_to < valid_from:
        raise ValidationFailure("The end date is before the start date.", code="bad_dates")
    basic = account(company.pk, basic_account_id, "Basic pay expense account", {"expense"})
    try:
        with transaction.atomic():
            rs = PayrollRuleSet.objects.unscoped().create(
                company=company, name=name, valid_from=valid_from, valid_to=valid_to, basic_account=basic, basic_taxable=basic_taxable, basic_pensionable=basic_pensionable,
                annual_fixed_relief=num(annual_fixed_relief, "Fixed relief"), annual_relief_percent=num(annual_relief_percent, "Relief percent", high=HUNDRED),
                source_note=(source_note or "").strip()[:500], created_by=actor)
            _fill(company, rs, basic_account_id=basic_account_id, components=components or [], bands=bands or [])
            audit.record(action="payroll.rules.created", actor=actor, obj=rs, after={"name": name})
    except IntegrityError:
        raise Conflict("A rule set with that name already exists.", code="duplicate_name") from None
    return rs


def update_rule_set(*, actor, rule_set: PayrollRuleSet, components: list[CompIn], bands: list[BandIn], **fields) -> PayrollRuleSet:
    """Replace a draft rule set's contents. A reviewed set cannot be changed."""
    rbac.require_perm(actor, MANAGE, rule_set.company_id)
    with transaction.atomic():
        rs = PayrollRuleSet.objects.unscoped().select_for_update().get(pk=rule_set.pk)
        if rs.status != "draft":
            raise Conflict("A reviewed rule set cannot be changed. Copy it and edit the copy.", code="rule_set_reviewed")
        before = audit.snapshot(rs)
        for k in ("valid_from", "valid_to", "basic_taxable", "basic_pensionable"):
            if k in fields:
                setattr(rs, k, fields[k])
        if "name" in fields:
            rs.name = fields["name"].strip()
        if "source_note" in fields:
            rs.source_note = fields["source_note"].strip()[:500]
        if "basic_account_id" in fields:
            rs.basic_account = account(rs.company_id, fields["basic_account_id"], "Basic pay expense account", {"expense"})
        if "annual_fixed_relief" in fields:
            rs.annual_fixed_relief = num(fields["annual_fixed_relief"], "Fixed relief")
        if "annual_relief_percent" in fields:
            rs.annual_relief_percent = num(fields["annual_relief_percent"], "Relief percent", high=HUNDRED)
        if rs.valid_to is not None and rs.valid_to < rs.valid_from:
            raise ValidationFailure("The end date is before the start date.", code="bad_dates")
        rs.save()
        _fill(rs.company, rs, basic_account_id=rs.basic_account_id, components=components, bands=bands)
        audit.record(action="payroll.rules.updated", actor=actor, obj=rs, before=before, after=audit.snapshot(rs))
    return rs


def review_rule_set(*, actor, rule_set: PayrollRuleSet) -> PayrollRuleSet:
    """Sign a rule set off. The reviewer cannot be the person who created it, and a source note is needed."""
    rbac.require_perm(actor, REVIEW, rule_set.company_id)
    with transaction.atomic():
        rs = PayrollRuleSet.objects.unscoped().select_for_update().get(pk=rule_set.pk)
        if rs.status != "draft":
            raise Conflict("This rule set has already been reviewed.", code="already_reviewed")
        if rs.created_by_id == actor.pk:
            raise Conflict("Someone other than the person who wrote the rules must review them.", code="same_person")
        if not rs.source_note.strip():
            raise ValidationFailure("Say where these rules came from (the source note) before reviewing.", code="source_required")
        clash = PayrollRuleSet.objects.unscoped().filter(company_id=rs.company_id, status="reviewed").exclude(pk=rs.pk).filter(
            Q(valid_to__isnull=True) | Q(valid_to__gte=rs.valid_from))
        if rs.valid_to is not None:
            clash = clash.filter(valid_from__lte=rs.valid_to)
        if clash.exists():
            raise Conflict("Another reviewed rule set covers some of these dates. End that one first.", code="overlap")
        rs.status, rs.reviewed_by, rs.reviewed_at = "reviewed", actor, timezone.now()
        rs.save()
        audit.record(action="payroll.rules.reviewed", actor=actor, obj=rs)
    return rs


def copy_rule_set(*, actor, rule_set: PayrollRuleSet, name: str, valid_from: date) -> PayrollRuleSet:
    rbac.require_perm(actor, MANAGE, rule_set.company_id)
    comps = [CompIn(c.code, c.name, c.kind, c.calc, str(c.rate), str(c.amount), c.taxable, c.pensionable, c.reduces_taxable, c.expense_account_id, c.liability_account_id)
             for c in PayComponent.objects.unscoped().filter(rule_set=rule_set)]
    bands = [BandIn(str(b.lower), None if b.upper is None else str(b.upper), str(b.rate)) for b in TaxBand.objects.unscoped().filter(rule_set=rule_set)]
    return create_rule_set(actor=actor, company=rule_set.company, name=name, valid_from=valid_from, valid_to=None, basic_account_id=rule_set.basic_account_id,
                           basic_taxable=rule_set.basic_taxable, basic_pensionable=rule_set.basic_pensionable, annual_fixed_relief=str(rule_set.annual_fixed_relief),
                           annual_relief_percent=str(rule_set.annual_relief_percent), source_note="", components=comps, bands=bands)
