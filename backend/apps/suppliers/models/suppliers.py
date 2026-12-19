"""Supplier management: onboarding, documents, contracts. Scorecards are computed from receipts and inspections, never typed."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models.scoping import ScopedModel, TimeStamped

U = settings.AUTH_USER_MODEL


class SupplierProfile(ScopedModel, TimeStamped):
    """draft -> submitted -> approved (by someone other than the submitter) -> suspended -> approved again."""
    SCOPE_COMPANY = "company_id"
    SCOPE_VISIBILITY = "any"
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    supplier = models.OneToOneField("purchasing.Supplier", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, default="draft")
    contact_person = models.CharField(max_length=120, blank=True)
    tax_id = models.CharField(max_length=60, blank=True)
    category = models.CharField(max_length=80, blank=True)
    notes = models.CharField(max_length=1000, blank=True)
    submitted_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(U, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    suspended_reason = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=["draft", "submitted", "approved", "suspended"]), name="supplier_profile_status_known")]


class SupplierDocument(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "profile__company_id"
    SCOPE_VISIBILITY = "any"
    profile = models.ForeignKey(SupplierProfile, on_delete=models.PROTECT, related_name="documents")
    doc_type = models.CharField(max_length=60)  # e.g. registration certificate; the company chooses the words
    number = models.CharField(max_length=80, blank=True)
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    document_id = models.BigIntegerField(null=True, blank=True)  # the scanned file in the document library, when there is one
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")


class SupplierContract(ScopedModel, TimeStamped):
    SCOPE_COMPANY = "profile__company_id"
    SCOPE_VISIBILITY = "any"
    profile = models.ForeignKey(SupplierProfile, on_delete=models.PROTECT, related_name="contracts")
    reference = models.CharField(max_length=60)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    terms = models.CharField(max_length=1000, blank=True)
    value = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    document_id = models.BigIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(U, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["profile", "reference"], name="uniq_supplier_contract_ref"),
                       models.CheckConstraint(condition=models.Q(end_date__isnull=True) | models.Q(end_date__gte=models.F("start_date")), name="supplier_contract_dates")]
