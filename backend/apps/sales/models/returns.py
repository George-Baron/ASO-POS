"""Customer returns and refunds. A return is raised against one sale, approved (fail-closed) and then completed, which puts
the goods back in stock at their original cost, reverses the revenue and tax, and pays the customer back. Nothing is posted
until completion."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.workflow import WorkflowDocument


class SaleReturn(WorkflowDocument):
    WORKFLOW_TYPE = "sale_return"
    LOCK_EXEMPT_FIELDS = WorkflowDocument.LOCK_EXEMPT_FIELDS | {"cost_total", "completed_by", "completed_at"}  # written when the refund completes
    REFUND_METHODS = [("cash", "Cash"), ("bank", "Card or bank transfer")]

    sale = models.ForeignKey("sales.Sale", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    reason = models.CharField(max_length=500)
    refund_method = models.CharField(max_length=10, choices=REFUND_METHODS)
    subtotal = models.DecimalField(max_digits=20, decimal_places=4)
    tax_total = models.DecimalField(max_digits=20, decimal_places=4)
    total_value = models.DecimalField(max_digits=20, decimal_places=4)  # refunded to the customer; what the approval is asked about
    cost_total = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # filled at completion
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "client_key"], name="uniq_return_client_key"),
            models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_return_reference"),
            models.CheckConstraint(condition=models.Q(total_value__gt=0), name="return_total_positive"),
        ]
        indexes = [models.Index(fields=["company", "branch", "status"]), models.Index(fields=["sale"])]


class SaleReturnLine(models.Model):
    sale_return = models.ForeignKey(SaleReturn, on_delete=models.PROTECT, related_name="lines")
    sale_line = models.ForeignKey("sales.SaleLine", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    net_amount = models.DecimalField(max_digits=20, decimal_places=4)
    tax_amount = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="return_line_qty_positive")]
