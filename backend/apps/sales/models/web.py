"""The online shop. A web order is priced by the server, paid on Paystack, and only then posted like a till sale."""

from __future__ import annotations

import secrets

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped


def _token() -> str:
    return secrets.token_urlsafe(30)


class StoreSettings(ScopedModel, TimeStamped):
    """One per company. The shop is off until someone switches it on. The Paystack secret key is never stored here; it lives in the
    server's environment."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "full"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    enabled = models.BooleanField(default=False)
    terminal = models.ForeignKey("sales.Terminal", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    # Delivery fees are income too: where they are booked. Without it the shop refuses a delivery order (fail closed).
    delivery_income = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    # Web sales are posted in this user's name, so this user must hold the sales-manager permissions at the web terminal's branch.
    service_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")


class WebOrder(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"
    PENDING, PAID, DISPATCHED, DELIVERED, CANCELLED = "pending_payment", "paid", "dispatched", "delivered", "cancelled"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40)
    client_key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    public_token = models.CharField(max_length=60, default=_token)
    paystack_reference = models.CharField(max_length=80, unique=True)
    status = models.CharField(max_length=20, default="pending_payment")
    customer_name = models.CharField(max_length=200)
    customer_phone = models.CharField(max_length=40)
    customer_email = models.CharField(max_length=254)
    delivery_address = models.CharField(max_length=500)
    subtotal = models.DecimalField(max_digits=20, decimal_places=4)
    tax_total = models.DecimalField(max_digits=20, decimal_places=4)
    total = models.DecimalField(max_digits=20, decimal_places=4)  # goods + tax + delivery fee
    delivery_zone = models.ForeignKey("sales.DeliveryZone", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    delivery_fee = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    paid_at = models.DateTimeField(null=True, blank=True)
    sale = models.OneToOneField("sales.Sale", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    posting_error = models.CharField(max_length=500, blank=True)  # paid but not posted yet: why
    payment_issue = models.CharField(max_length=500, blank=True)  # Paystack said something that did not match: needs a person
    closing_note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "client_key"], name="uniq_weborder_client_key"),
                       models.UniqueConstraint(fields=["company", "reference"], name="uniq_weborder_reference"),
                       models.CheckConstraint(condition=models.Q(total__gt=0), name="weborder_total_positive"),
                       models.CheckConstraint(condition=models.Q(status__in=["pending_payment", "paid", "dispatched", "delivered", "cancelled"]),
                                              name="weborder_status_known")]
        indexes = [models.Index(fields=["company", "status"])]


class WebOrderLine(ScopedModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    order = models.ForeignKey(WebOrder, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    sku = models.CharField(max_length=60)
    name = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_price = models.DecimalField(max_digits=20, decimal_places=4)
    tax_rate = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    line_subtotal = models.DecimalField(max_digits=20, decimal_places=4)
    line_tax = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        ordering = ["order_id", "line_no"]
        constraints = [models.UniqueConstraint(fields=["order", "line_no"], name="uniq_weborder_line_no")]


class PaymentEventLog(models.Model):
    """Every Paystack message that reached us with a valid signature, and what we did with it. For audit and for support."""

    reference = models.CharField(max_length=80, db_index=True)
    event = models.CharField(max_length=60)
    outcome = models.CharField(max_length=40)  # paid, already_paid, ignored, amount_mismatch, unknown_order, not_success
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
