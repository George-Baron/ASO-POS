"""Quality: inspection plans, inspections, non-conformances and corrective actions."""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from apps.core.models.scoping import ScopedModel, TimeStamped

U = settings.AUTH_USER_MODEL


class InspectionPlan(ScopedModel, TimeStamped):
    """What to check. criteria = [{"name", "kind": "pass_fail" | "measure", "min", "max"}] (min/max typed by the company, for measures)."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=200)
    source_type = models.CharField(max_length=20, default="goods_receipt")  # goods_receipt | production | other
    variant = models.ForeignKey("catalog.Variant", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    criteria = models.JSONField(default=list)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("code"), "company", name="uniq_inspection_plan_code")]


class Inspection(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    plan = models.ForeignKey(InspectionPlan, on_delete=models.PROTECT, related_name="+")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    batch_id = models.BigIntegerField(null=True, blank=True)
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.CharField(max_length=40, blank=True)
    supplier_id = models.BigIntegerField(null=True, blank=True)  # plain id; the supplier module reads it for scorecards
    status = models.CharField(max_length=10, default="open")  # open | passed | failed
    results = models.JSONField(default=dict)
    notes = models.CharField(max_length=500, blank=True)
    inspected_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    hold_ref = models.CharField(max_length=40, blank=True)  # the stock hold a failed inspection placed
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="uniq_inspection_reference"),
                       models.UniqueConstraint(fields=["company", "plan", "source_type", "source_id", "variant"], condition=~models.Q(source_id=""),
                                               name="uniq_inspection_per_source"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0), name="inspection_qty_positive"),
                       models.CheckConstraint(condition=models.Q(status__in=["open", "passed", "failed"]), name="inspection_status_known")]


class NonConformance(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    inspection = models.ForeignKey(Inspection, null=True, blank=True, on_delete=models.PROTECT, related_name="non_conformances")
    variant = models.ForeignKey("catalog.Variant", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    supplier_id = models.BigIntegerField(null=True, blank=True)
    description = models.CharField(max_length=1000)
    severity = models.CharField(max_length=10, default="minor")  # minor | major | critical
    status = models.CharField(max_length=10, default="open")  # open | closed
    disposition = models.CharField(max_length=20, blank=True)  # use_as_is | rework | scrap | return_to_supplier
    hold_ref = models.CharField(max_length=40, blank=True)
    closed_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="uniq_ncr_reference"),
                       models.CheckConstraint(condition=models.Q(status__in=["open", "closed"]), name="ncr_status_known")]


class CorrectiveAction(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "ncr__company_id"
    SCOPE_BRANCH = "ncr__branch_id"
    ncr = models.ForeignKey(NonConformance, on_delete=models.PROTECT, related_name="actions")
    description = models.CharField(max_length=500)
    owner_name = models.CharField(max_length=120, blank=True)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, default="open")  # open | done | verified
    done_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    verified_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")
