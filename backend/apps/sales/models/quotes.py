"""Quotations and customer orders. Paper documents: they price, track and hand over a deal; they do not move stock or post to the
ledger (the sale itself, at the till, still does). A quotation can be edited while it is a draft; after that it only changes status."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


class _Doc(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    customer_id = models.BigIntegerField(null=True, blank=True)  # loose link to a customer; sales never imports customers
    customer_name = models.CharField(max_length=200)  # kept on the document, so it reads the same later
    customer_phone = models.CharField(max_length=40, blank=True)
    memo = models.CharField(max_length=500, blank=True)
    subtotal = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    tax_total = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True


class Quotation(_Doc):
    STATUSES = ["draft", "sent", "accepted", "declined", "ordered"]  # "expired" is worked out from the date, never stored

    status = models.CharField(max_length=10, default="draft")
    valid_until = models.DateField()
    client_key = models.CharField(max_length=64)
    decline_reason = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_quote_client_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_quote_reference"),
                       models.CheckConstraint(condition=models.Q(status__in=["draft", "sent", "accepted", "declined", "ordered"]), name="quote_status_known")]


class SalesOrder(_Doc):
    status = models.CharField(max_length=20, default="open")  # awaiting_approval, open, fulfilled, cancelled
    hold_reasons = models.CharField(max_length=300, blank=True)  # why it waits for approval: credit_limit, discount
    sales_rep = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quotation = models.OneToOneField(Quotation, null=True, blank=True, on_delete=models.PROTECT, related_name="order")
    order_date = models.DateField()
    promised_date = models.DateField(null=True, blank=True)
    client_key = models.CharField(max_length=64)
    closing_note = models.CharField(max_length=500, blank=True)  # why it was cancelled, or how it was fulfilled

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_order_client_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_order_reference"),
                       models.CheckConstraint(condition=models.Q(status__in=["awaiting_approval", "open", "fulfilled", "cancelled"]), name="order_status_known")]


class _Line(ScopedModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    sku = models.CharField(max_length=60)
    name = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_price = models.DecimalField(max_digits=20, decimal_places=4)
    discount_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    tax_rate = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    line_subtotal = models.DecimalField(max_digits=20, decimal_places=4)
    line_tax = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        abstract = True
        ordering = ["line_no"]


class QuotationLine(_Line):
    quotation = models.ForeignKey(Quotation, on_delete=models.CASCADE, related_name="lines")

    class Meta(_Line.Meta):
        constraints = [models.UniqueConstraint(fields=["quotation", "line_no"], name="uniq_quote_line_no"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0), name="quote_line_qty_positive")]


class SalesOrderLine(_Line):
    order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name="lines")

    class Meta(_Line.Meta):
        constraints = [models.UniqueConstraint(fields=["order", "line_no"], name="uniq_order_line_no"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0), name="order_line_qty_positive")]
