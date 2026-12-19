"""CSV export of master data. Needs the export permission and the permission to view that data; cells that start like a formula are neutralised."""
from __future__ import annotations

import csv
import io

from apps.catalog.models import Variant
from apps.core.exceptions import ValidationFailure
from apps.core.services import rbac
from apps.customers.models import Customer
from apps.purchasing.models import Supplier

VIEW = {"customers": "customers.customer.view", "suppliers": "purchasing.supplier.view", "products": "catalog.product.view"}


def _safe(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def export_csv(*, actor, company, kind: str) -> bytes:
    if kind not in VIEW:
        raise ValidationFailure("Unknown export kind.", code="bad_kind")
    rbac.require_company_perm(actor, "datajobs.export.run", company.pk)
    rbac.require_company_perm(actor, VIEW[kind], company.pk)
    b = io.StringIO()
    w = csv.writer(b)
    if kind == "customers":
        w.writerow(["name", "phone", "email"])
        for c in Customer.objects.unscoped().filter(company=company, is_active=True).order_by("name"):
            w.writerow([_safe(c.name), _safe(c.phone), _safe(c.email)])
    elif kind == "suppliers":
        w.writerow(["code", "name", "phone", "email", "address", "payment_terms_days"])
        for s in Supplier.objects.unscoped().filter(company=company, is_active=True).order_by("code"):
            w.writerow([s.code, _safe(s.name), _safe(s.phone), _safe(s.email), _safe(s.address), s.payment_terms_days])
    else:
        w.writerow(["sku", "name", "unit_code"])
        for v in Variant.objects.unscoped().filter(company=company, is_active=True, is_default=True).select_related("product__unit").order_by("sku"):
            w.writerow([v.sku, _safe(v.product.name), v.product.unit.code])
    return b.getvalue().encode()
