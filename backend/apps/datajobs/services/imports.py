"""Import customers, suppliers and products from CSV through the same services the screens use (so every rule and permission still applies)."""
from __future__ import annotations

import csv
import hashlib
import io

from django.db import transaction

from apps.catalog.models import Unit, Variant
from apps.catalog.services import catalogue as cat
from apps.core.exceptions import DomainError, ValidationFailure
from apps.core.services import audit, rbac
from apps.customers.models import Customer
from apps.customers.services import customers as cust
from apps.datajobs.models import ImportJob, ImportRowError
from apps.purchasing.models import Supplier
from apps.purchasing.services import suppliers as sup

NEEDS = {"customers": "customers.customer.create", "suppliers": "purchasing.supplier.manage", "products": "catalog.product.manage"}
MAX_ROWS, MAX_BYTES = 5000, 5 * 1024 * 1024
KINDS = {
    "customers": {"required": ["name"], "optional": ["phone", "email"]},
    "suppliers": {"required": ["code", "name"], "optional": ["phone", "email", "address", "payment_terms_days"]},
    "products": {"required": ["sku", "name", "unit_code"], "optional": []},
}


def template(kind: str) -> str:
    if kind not in KINDS:
        raise ValidationFailure("Unknown import kind.", code="bad_kind")
    return ",".join(KINDS[kind]["required"] + KINDS[kind]["optional"]) + "\n"


def _row(kind, actor, company, r) -> str:
    """Returns 'created' or 'skipped'; raises DomainError for a bad row."""
    if kind == "customers":
        phone = cust.normalise_phone(r.get("phone", ""))
        if phone and Customer.objects.unscoped().filter(company=company, phone_normalised=phone).exists():
            return "skipped"
        cust.create_customer(actor=actor, company=company, name=r["name"], phone=r.get("phone", ""), email=r.get("email", ""))
    elif kind == "suppliers":
        if Supplier.objects.unscoped().filter(company=company, code=r["code"].strip().upper()).exists():
            return "skipped"
        try:
            terms = int(r.get("payment_terms_days") or 0)
        except ValueError:
            raise ValidationFailure("payment_terms_days must be a whole number.", code="bad_number") from None
        sup.create_supplier(actor=actor, company=company, code=r["code"], name=r["name"], phone=r.get("phone", ""), email=r.get("email", ""),
                            address=r.get("address", ""), payment_terms_days=terms)
    else:
        if Variant.objects.unscoped().filter(company=company, sku=r["sku"].strip().upper()).exists():
            return "skipped"
        unit = Unit.objects.unscoped().filter(company=company, code__iexact=r["unit_code"].strip()).first()
        if unit is None:
            raise ValidationFailure(f"Unknown unit {r['unit_code']}. Create the unit first.", code="unknown_unit")
        cat.create_product(actor=actor, company=company, name=r["name"].strip(), unit=unit, sku=r["sku"])
    return "created"


def run_import(*, actor, company, kind: str, filename: str, content: bytes) -> ImportJob:
    rbac.require_company_perm(actor, "datajobs.import.run", company.pk)
    if kind not in KINDS:
        raise ValidationFailure("Unknown import kind.", code="bad_kind")
    rbac.require_company_perm(actor, NEEDS[kind], company.pk)  # refuse the whole file up front, not row by row
    if not content or len(content) > MAX_BYTES:
        raise ValidationFailure("The file is empty or larger than 5 MB.", code="file_size")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationFailure("Save the file as CSV (UTF-8) and try again.", code="bad_encoding") from None
    reader = csv.DictReader(io.StringIO(text))
    headers = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in KINDS[kind]["required"] if c not in headers]
    if missing:
        raise ValidationFailure(f"Missing column(s): {', '.join(missing)}.", code="missing_columns")
    reader.fieldnames = headers
    rows = list(reader)
    if len(rows) > MAX_ROWS:
        raise ValidationFailure(f"At most {MAX_ROWS} rows per file.", code="too_many_rows")
    job = ImportJob.objects.unscoped().create(company=company, kind=kind, filename=filename[:200], sha256=hashlib.sha256(content).hexdigest(), total=len(rows), created_by=actor)
    for i, raw in enumerate(rows, start=2):  # row 1 is the header
        r = {k: (v or "").strip() for k, v in raw.items() if k}
        try:
            missing_vals = [c for c in KINDS[kind]["required"] if not r.get(c)]
            if missing_vals:
                raise ValidationFailure(f"{', '.join(missing_vals)} is empty.", code="value_required")
            with transaction.atomic():  # a bad row rolls back alone
                result = _row(kind, actor, company, r)
            job.created_rows += result == "created"
            job.skipped_rows += result == "skipped"
        except DomainError as e:
            job.error_rows += 1
            ImportRowError.objects.unscoped().create(job=job, row_no=i, code=e.code, message=str(e.message)[:300], raw=r)
    job.save()
    audit.record(action="datajobs.import", actor=actor, obj=job, extra={"kind": kind, "created": job.created_rows, "skipped": job.skipped_rows, "errors": job.error_rows})
    return job
