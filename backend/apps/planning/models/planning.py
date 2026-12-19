"""Material requirements planning: what open production orders still need, against what is available and already on order."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class MrpRun(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    requisition = models.ForeignKey("purchasing.Requisition", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # a request to buy; never a purchase order
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_mrp_client_key"),
                       models.UniqueConstraint(fields=["company", "reference"], name="uniq_mrp_reference")]


class MrpLine(ScopedModel):
    SCOPE_COMPANY = "run__company_id"
    SCOPE_BRANCH = "run__branch_id"
    run = models.ForeignKey(MrpRun, on_delete=models.PROTECT, related_name="lines")
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    required = models.DecimalField(max_digits=20, decimal_places=4)
    available = models.DecimalField(max_digits=20, decimal_places=4)
    incoming = models.DecimalField(max_digits=20, decimal_places=4)
    shortage = models.DecimalField(max_digits=20, decimal_places=4)
