"""The record that the company's accountant reviewed the chart of accounts. Only a record: it blocks release until one exists."""
from __future__ import annotations

from datetime import date

from apps.accounting.models import ChartReview
from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.services import audit, rbac


def record_review(*, actor, company: Company, reviewer_name: str, reviewed_on: date, note: str = "") -> ChartReview:
    rbac.require_perm(actor, "accounting.account.manage", company.pk)
    name = (reviewer_name or "").strip()[:200]
    if not name:
        raise ValidationFailure("Give the name of the accountant who reviewed the chart.", code="name_required")
    r = ChartReview.objects.unscoped().create(company=company, reviewer_name=name, reviewed_on=reviewed_on, note=(note or "").strip()[:500], recorded_by=actor)
    audit.record(action="accounting.chart.reviewed", actor=actor, obj=r, after={"reviewer": name, "on": str(reviewed_on)})
    return r


def latest(actor, company_id: int):
    rbac.require_perm(actor, "accounting.account.view", company_id)
    return ChartReview.objects.unscoped().filter(company_id=company_id).order_by("-id").first()
