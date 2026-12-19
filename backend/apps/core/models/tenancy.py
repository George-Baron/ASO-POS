from django.contrib.postgres.fields import ArrayField
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from .scoping import ScopedModel, TimeStamped


class Organisation(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "companies__id"
    SCOPE_VISIBILITY = "any"
    SCOPE_DISTINCT = True

    name = models.CharField(max_length=200, unique=True)
    is_active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return self.name


class Company(ScopedModel, TimeStamped):
    """A legal entity: own chart of accounts, base currency and fiscal calendar (later phases)."""

    SCOPE_COMPANY = "id"
    SCOPE_VISIBILITY = "any"

    organisation = models.ForeignKey(Organisation, on_delete=models.PROTECT, related_name="companies")
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=200)
    base_currency = models.CharField(max_length=3, default="NGN")
    fiscal_year_start_month = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    is_active = models.BooleanField(default=True)
    # Document types the company has explicitly declared low-risk: with no matching approval policy they are
    # auto-approved (and audited). Any other type with no matching policy is blocked (fail closed).
    # Hours a pending approval may wait before it is escalated (in-app alert to approvers and administrators). Empty = never.
    approval_escalation_hours = models.PositiveIntegerField(null=True, blank=True)
    auto_approve_doc_types = ArrayField(models.CharField(max_length=60), default=list, blank=True)

    class Meta:
        verbose_name_plural = "companies"

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class Branch(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "id"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="branches")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)
    # A closed branch (is_active False) refuses new transactions but keeps its history; see rbac.require_perm.
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_reason = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        verbose_name_plural = "branches"
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="uniq_branch_code_per_company")]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class Warehouse(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="warehouses")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="warehouses")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="uniq_warehouse_code_per_company")
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class StockLocation(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "company_id"
    SCOPE_BRANCH = "branch_id"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="stock_locations")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="stock_locations")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="locations")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children")
    ZONE, BIN, RECEIVING, PACKING, DISPATCH, TRANSIT = "zone", "bin", "receiving", "packing", "dispatch", "transit"
    KINDS = [(ZONE, "Zone"), (BIN, "Bin"), (RECEIVING, "Receiving"), (PACKING, "Packing"), (DISPATCH, "Dispatch"), (TRANSIT, "In transit")]

    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=12, choices=KINDS, default=BIN)
    barcode = models.CharField(max_length=60, blank=True, default="")  # printed on the shelf label, scanned in the app
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "code"]
        constraints = [
            models.UniqueConstraint(fields=["warehouse", "code"], name="uniq_location_code_per_warehouse"),
            models.UniqueConstraint(fields=["company", "barcode"], condition=~models.Q(barcode=""),
                                    name="uniq_location_barcode_per_company"),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"
