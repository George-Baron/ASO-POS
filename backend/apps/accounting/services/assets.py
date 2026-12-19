"""Fixed assets and monthly depreciation. Straight line over a life the company types for each asset, reviewed by a different person before it depreciates.
One run is one balanced journal for the whole period; a closed period refuses it; running a period twice does nothing the second time."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from apps.accounting.models import Account, DepreciationLine, DepreciationRun, FiscalPeriod, FixedAsset
from apps.accounting.services.posting import JLine, post_entry
from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac

VIEW, MANAGE, REVIEW, RUN = "accounting.asset.view", "accounting.asset.manage", "accounting.asset.review", "accounting.asset.depreciate"
ZERO, FOUR = Decimal(0), Decimal("0.0001")


def _q(v: Decimal) -> Decimal:
    return v.quantize(FOUR, rounding=ROUND_HALF_UP)


def _dec(v, what, *, allow_zero=False) -> Decimal:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ValidationFailure(f"The {what} must be a number.", code="bad_number") from None
    if not d.is_finite() or d < 0 or (d == 0 and not allow_zero) or d != d.quantize(FOUR):
        raise ValidationFailure(f"The {what} must be {'zero or more' if allow_zero else 'more than zero'}, with at most 4 decimals.", code="bad_amount")
    return d


def _acct(company, pk, types, label):
    a = Account.objects.unscoped().filter(pk=pk, company=company).first() if pk else None
    if a is None or a.type not in types or not a.is_postable or not a.is_active:
        raise ValidationFailure(f"Pick an active {label} account of this company.", code="bad_account")
    return a


def create_asset(*, actor, company: Company, branch: Branch | None, code: str, name: str, cost, salvage_value, life_months: int, in_service_date: date,
                 asset_account_id: int, accumulated_account_id: int, expense_account_id: int) -> FixedAsset:
    rbac.require_perm(actor, MANAGE, company.pk)
    code, name = (code or "").strip()[:40], (name or "").strip()[:200]
    if not code or not name:
        raise ValidationFailure("An asset needs a code and a name.", code="name_required")
    c, sv = _dec(cost, "cost"), _dec(salvage_value or 0, "salvage value", allow_zero=True)
    if sv > c:
        raise ValidationFailure("The salvage value cannot be more than the cost.", code="bad_salvage")
    if not isinstance(life_months, int) or life_months <= 0 or life_months > 1200:
        raise ValidationFailure("Give the life in whole months, more than zero.", code="bad_life")
    a1, a2, a3 = (_acct(company, asset_account_id, ("asset",), "asset"), _acct(company, accumulated_account_id, ("asset",), "accumulated depreciation"),
                  _acct(company, expense_account_id, ("expense",), "depreciation expense"))
    if FixedAsset.objects.unscoped().filter(company=company, code=code).exists():
        raise Conflict("An asset with this code already exists.", code="code_exists")
    a = FixedAsset.objects.unscoped().create(company=company, branch=branch, code=code, name=name, cost=c, salvage_value=sv, life_months=life_months,
                                             in_service_date=in_service_date, asset_account=a1, accumulated_account=a2, expense_account=a3, created_by=actor)
    audit.record(action="accounting.asset.created", actor=actor, obj=a, after={"code": code, "cost": str(c), "life_months": life_months})
    return a


def review_asset(*, actor, asset: FixedAsset) -> FixedAsset:
    rbac.require_perm(actor, REVIEW, asset.company_id)
    with transaction.atomic():
        a = FixedAsset.objects.unscoped().select_for_update().get(pk=asset.pk)
        if a.created_by_id == actor.pk:
            raise Conflict("A different person must review an asset you typed in.", code="same_person")
        if a.status != "draft":
            raise Conflict("Only a draft asset can be reviewed.", code="bad_state")
        a.status, a.reviewed_by, a.reviewed_at = "active", actor, timezone.now()
        a.save()
        audit.record(action="accounting.asset.reviewed", actor=actor, obj=a, after={"life_months": a.life_months, "cost": str(a.cost)})
    return a


def retire_asset(*, actor, asset: FixedAsset, on: date, reason: str) -> FixedAsset:
    rbac.require_perm(actor, MANAGE, asset.company_id)
    if not (reason or "").strip():
        raise ValidationFailure("A reason is required.", code="reason_required")
    with transaction.atomic():
        a = FixedAsset.objects.unscoped().select_for_update().get(pk=asset.pk)
        if a.status == "retired":
            raise Conflict("Already retired.", code="bad_state")
        a.status, a.retired_on = "retired", on
        a.save()
        audit.record(action="accounting.asset.retired", actor=actor, obj=a, extra={"reason": reason.strip()[:500]})
    return a


def monthly_amount(a: FixedAsset) -> Decimal:
    return _q((a.cost - a.salvage_value) / a.life_months)


def due_for(a: FixedAsset, period: FiscalPeriod) -> Decimal:
    """This asset's charge for the period: a full month from the month it goes into service, never past cost less salvage, none once retired."""
    if a.status != "active" or a.in_service_date > period.end_date or (a.retired_on and a.retired_on < period.start_date):
        return ZERO
    left = a.cost - a.salvage_value - a.accumulated
    return max(min(monthly_amount(a), left), ZERO)


def run_depreciation(*, actor, company: Company, period: FiscalPeriod) -> DepreciationRun:
    rbac.require_perm(actor, RUN, company.pk)
    with transaction.atomic():
        per = FiscalPeriod.objects.unscoped().select_for_update().get(pk=period.pk, company=company)
        if (done := DepreciationRun.objects.unscoped().filter(company=company, period=per).first()) is not None:
            return done  # one run per period: running it again changes nothing
        earlier = FiscalPeriod.objects.unscoped().filter(company=company, end_date__lt=per.start_date).exclude(
            pk__in=DepreciationRun.objects.unscoped().filter(company=company).values("period_id")).order_by("start_date")
        for e in earlier:
            if any(due_for(a, e) > 0 or (a.status == "active" and a.in_service_date <= e.end_date and a.cost - a.salvage_value - a.accumulated > 0)
                   for a in FixedAsset.objects.unscoped().filter(company=company, status="active")):
                raise Conflict(f"Run depreciation for {e.name} first; periods are done in order.", code="earlier_period_not_run")
        assets = list(FixedAsset.objects.unscoped().select_for_update().filter(company=company, status="active").order_by("code"))
        charges = [(a, due_for(a, per)) for a in assets]
        charges = [(a, c) for a, c in charges if c > 0]
        if not charges:
            raise Conflict("No asset has depreciation due in this period.", code="nothing_to_depreciate")
        by_exp: dict[int, Decimal] = {}
        by_acc: dict[int, Decimal] = {}
        for a, c in charges:
            by_exp[a.expense_account_id] = by_exp.get(a.expense_account_id, ZERO) + c
            by_acc[a.accumulated_account_id] = by_acc.get(a.accumulated_account_id, ZERO) + c
        total = sum((c for _, c in charges), ZERO)
        lines = [JLine(k, debit=v, description=f"Depreciation {per.name}") for k, v in by_exp.items()] + [JLine(k, credit=v, description=f"Depreciation {per.name}") for k, v in by_acc.items()]
        je = post_entry(actor=actor, company=company, branch=None, entry_date=per.end_date, source_type="depreciation_run", source_id=str(per.pk), memo=f"Depreciation {per.name}", lines=lines)
        run = DepreciationRun.objects.unscoped().create(company=company, period=per, total=total, journal_id=je.pk, by=actor)
        for a, c in charges:
            DepreciationLine.objects.create(run=run, asset=a, amount=c)
            a.accumulated += c
            a.save(update_fields=["accumulated", "updated_at"])
        audit.record(action="accounting.depreciation.run", actor=actor, obj=run, after={"period": per.name, "total": str(total), "journal": je.reference, "assets": len(charges)})
    return run


def assets_for(actor, company_id: int):
    rbac.require_perm(actor, VIEW, company_id)
    return FixedAsset.objects.unscoped().filter(company_id=company_id).order_by("code")


def runs_for(actor, company_id: int):
    rbac.require_perm(actor, VIEW, company_id)
    return DepreciationRun.objects.unscoped().filter(company_id=company_id).select_related("period").order_by("-period__start_date")
