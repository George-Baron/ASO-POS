"""Sales: the till-facing sale document (architecture §4.6). Sales rows are append-only; voids and returns will be
separate documents that post reversals."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.models.appendonly import AppendOnlyModel
from apps.core.models.scoping import ScopedModel
from apps.core.models.tenancy import TimeStamped

METHODS = [("cash", "Cash"), ("card", "Card"), ("transfer", "Bank transfer")]  # what a cashier may tender
STORED_METHODS = [*METHODS, ("points", "Loyalty points")]  # points are never tendered: the server adds them from redeem_points


class Terminal(ScopedModel, TimeStamped):
    """A till. Receipt numbers run per terminal; the stock location is where its sales are issued from."""

    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    stock_location = models.ForeignKey("core.StockLocation", on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=12)
    name = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="uniq_terminal_code_per_company")]

    def __str__(self) -> str:
        return self.code


class SalesSettings(ScopedModel, TimeStamped):
    """Company-wide till rules. No row, or 0, means cashiers may not give discounts."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "full"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    max_discount_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    receipt_header = models.CharField(max_length=300, blank=True)  # printed under the company name: address, phone
    receipt_footer = models.CharField(max_length=300, blank=True)  # printed at the bottom: thanks, returns policy
    # VAT. Off until the company switches it on. When on, the server sets each line's rate from the product's VAT class
    # (standard -> vat_rate, zero-rated and exempt -> 0) and ignores whatever rate a till sends. Prices are exclusive of VAT.
    vat_enabled = models.BooleanField(default=False)
    vat_rate = models.DecimalField(max_digits=7, decimal_places=4, default=Decimal("7.5"))
    # Till rules the company types in. None of these has a built-in value: nothing set means the rule is off (fail closed).
    shift_variance_limit = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)  # above this a second person must approve a close; empty = not enforced
    loyalty_value_per_point = models.DecimalField(max_digits=20, decimal_places=4, default=0)  # money one point is worth at the till; 0 = redemption off
    loyalty_offline_daily_cap = models.PositiveIntegerField(default=0)  # most points one terminal may redeem per day; 0 = none allowed

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(max_discount_percent__gte=0, max_discount_percent__lte=100), name="discount_limit_range"),
                       models.CheckConstraint(condition=models.Q(vat_rate__gte=0, vat_rate__lte=100), name="vat_rate_range")]


class PostingAccounts(ScopedModel, TimeStamped):
    """Which ledger accounts a sale posts to. One row per company; sales are refused until it is complete."""

    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "full"

    company = models.OneToOneField("core.Company", on_delete=models.PROTECT, related_name="+")
    cash = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    bank = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    revenue = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    vat_payable = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    cogs = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    inventory = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    # What customers owe us. Optional until customer invoices are used; set on its own, not with the six till accounts.
    receivable = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    # Optional till accounts, set on their own: where a drawer difference goes, and the liability points redeemed are paid from.
    cash_over_short = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    loyalty_liability = models.ForeignKey("accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+")


class Sale(AppendOnlyModel):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey(Terminal, on_delete=models.PROTECT, related_name="+")
    client_txn_id = models.CharField(max_length=64)  # generated on the till; makes retries and offline replays safe
    receipt_no = models.CharField(max_length=40)
    sold_at = models.DateTimeField()  # when the till made the sale
    request_hash = models.CharField(max_length=64)
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    sales_rep = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # whose sale it counts as, for commission
    redeemed_points = models.PositiveIntegerField(default=0)  # loyalty points spent on this sale (paid as a "points" payment)
    customer_id = models.BigIntegerField(null=True, blank=True)  # a loose link: sales never imports customers; the loyalty side checks it
    currency = models.CharField(max_length=3)
    subtotal = models.DecimalField(max_digits=20, decimal_places=4)  # before tax
    tax_total = models.DecimalField(max_digits=20, decimal_places=4)
    total = models.DecimalField(max_digits=20, decimal_places=4)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["terminal", "client_txn_id"], name="uniq_sale_per_terminal_txn"),
            models.UniqueConstraint(fields=["company", "receipt_no"], name="uniq_sale_receipt_per_company"),
            models.CheckConstraint(condition=models.Q(total__gt=0), name="sale_total_positive"),
        ]
        indexes = [models.Index(fields=["company", "branch", "sold_at"])]


class SaleLine(AppendOnlyModel):
    SCOPE_COMPANY = "sale__company_id"
    SCOPE_BRANCH = "sale__branch_id"

    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    variant = models.ForeignKey("catalog.Variant", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=20, decimal_places=4)
    unit_price = models.DecimalField(max_digits=20, decimal_places=4)
    tax_rate = models.DecimalField(max_digits=7, decimal_places=4, default=0)  # percent
    net_amount = models.DecimalField(max_digits=20, decimal_places=4)
    tax_amount = models.DecimalField(max_digits=20, decimal_places=4)
    cost_amount = models.DecimalField(max_digits=20, decimal_places=4)
    # Pricing trail: what the server's price lists said at the sale date, and where the charged price came from.
    list_price = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    price_list_id = models.PositiveBigIntegerField(null=True, blank=True)  # plain id: sales never imports pricing models
    price_source = models.CharField(max_length=10, default="till")  # "list" (server price) or "till" (till's own price)
    price_differs = models.BooleanField(default=False)  # the till charged a different price than the list said
    discount_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)  # taken off unit_price x quantity before tax
    # Packaging snapshot: quantity and unit_price are per pack; stock moved base_quantity base units (= quantity x factor).
    # Frozen here so a later pack-size or price edit never changes what this line says.
    packaging_id = models.BigIntegerField(null=True, blank=True)  # plain id: sales reads catalog only through selectors
    packaging_name = models.CharField(max_length=80, blank=True)  # the pack name, or the unit name when sold by the base unit
    factor = models.DecimalField(max_digits=20, decimal_places=4, default=1)
    base_quantity = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        ordering = ["sale_id", "line_no"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="saleline_quantity_positive"),
            models.UniqueConstraint(fields=["sale", "line_no"], name="uniq_saleline_no"),
        ]


class SaleLineBatch(AppendOnlyModel):
    """Which batches a batch-tracked line was taken from (chosen first-expiry-first-out). One line may span several batches."""

    SCOPE_COMPANY = "sale_line__sale__company_id"
    SCOPE_BRANCH = "sale_line__sale__branch_id"

    sale_line = models.ForeignKey(SaleLine, on_delete=models.PROTECT, related_name="batches")
    batch_id = models.BigIntegerField()  # plain id: sales reads catalog only through selectors
    batch_number = models.CharField(max_length=60)
    expiry_on = models.DateField(null=True, blank=True)
    quantity = models.DecimalField(max_digits=20, decimal_places=4)  # base units

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="salelinebatch_qty_positive")]


class SalePayment(AppendOnlyModel):
    SCOPE_COMPANY = "sale__company_id"
    SCOPE_BRANCH = "sale__branch_id"

    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="payments")
    method = models.CharField(max_length=10, choices=STORED_METHODS)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    reference = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="salepayment_amount_positive")]
