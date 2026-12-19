"""Customer invoices and receipts (accounts receivable). An invoice is raised from a customer order and posts what the customer
owes; a receipt records money paid against one invoice. Nothing is edited: a mistake is undone by a reversal."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.appendonly import AppendOnlyModel

from .quotes import SalesOrder


class SalesInvoice(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    order = models.ForeignKey(SalesOrder, on_delete=models.PROTECT, related_name="invoices")
    customer_id = models.BigIntegerField(null=True, blank=True)
    customer_name = models.CharField(max_length=200)
    invoice_date = models.DateField()
    due_date = models.DateField()
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    sales_rep = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    memo = models.CharField(max_length=500, blank=True)
    subtotal = models.DecimalField(max_digits=20, decimal_places=4)
    tax_total = models.DecimalField(max_digits=20, decimal_places=4)
    total = models.DecimalField(max_digits=20, decimal_places=4)  # what the customer owes
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_sinv_client_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_sinv_reference"),
                       models.CheckConstraint(condition=models.Q(total__gt=0), name="sinv_total_positive")]
        indexes = [models.Index(fields=["company", "due_date"])]


class SalesInvoiceLine(AppendOnlyModel):
    SCOPE_COMPANY = "invoice__company_id"
    SCOPE_BRANCH = "invoice__branch_id"

    invoice = models.ForeignKey(SalesInvoice, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    sku = models.CharField(max_length=60)
    name = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_price = models.DecimalField(max_digits=20, decimal_places=4)
    discount_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    tax_rate = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    line_subtotal = models.DecimalField(max_digits=20, decimal_places=4)
    line_tax = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        ordering = ["invoice_id", "line_no"]
        constraints = [models.UniqueConstraint(fields=["invoice", "line_no"], name="uniq_sinv_line_no")]


class SalesInvoiceReversal(AppendOnlyModel):
    SCOPE_COMPANY = "invoice__company_id"
    SCOPE_BRANCH = "invoice__branch_id"

    invoice = models.OneToOneField(SalesInvoice, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class CustomerReceipt(AppendOnlyModel):
    """Money received from a customer against one invoice (part or all): debits cash or bank, credits what customers owe."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    invoice = models.ForeignKey(SalesInvoice, on_delete=models.PROTECT, related_name="receipts")
    deposited_to = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    received_at = models.DateField()
    payment_ref = models.CharField(max_length=100, blank=True)  # transfer reference or cheque number
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_crcpt_client_key"),
                       models.UniqueConstraint(fields=["company", "branch", "reference"], name="uniq_crcpt_reference"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="crcpt_amount_positive")]


class CustomerReceiptReversal(AppendOnlyModel):
    SCOPE_COMPANY = "receipt__company_id"
    SCOPE_BRANCH = "receipt__branch_id"

    receipt = models.OneToOneField(CustomerReceipt, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=500)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
