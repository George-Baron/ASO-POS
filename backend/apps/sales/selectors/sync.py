"""What a till downloads to sell offline: the company's variants with barcodes and the current list price."""

from __future__ import annotations

from datetime import date

from django.db.models import Prefetch

from apps.catalog.models import Barcode, Variant
from apps.catalog.selectors import packaging as pack_sel
from apps.core.exceptions import ValidationFailure
from apps.inventory.pricing.lookup import resolve_price

MAX_PAGE = 500


def catalogue_page(*, company_id: int, branch_id: int, after: int = 0, limit: int = 200) -> tuple[list[dict], int | None]:
    """Variants after the cursor (by id), oldest first. ``next_after`` is None on the last page. The price is the
    quantity-one list price today; None means no live list prices it, and the till must not invent one."""
    limit = max(1, min(limit, MAX_PAGE))
    rows = list(Variant.objects.unscoped().filter(company_id=company_id, id__gt=after).select_related("product", "product__unit")
                .prefetch_related(Prefetch("barcodes", queryset=Barcode.objects.unscoped())).order_by("id")[: limit + 1])
    more = len(rows) > limit
    rows = rows[:limit]
    today = date.today()
    packs = pack_sel.packs_for_variants({v.pk for v in rows}, usage="sales")
    out = []
    for v in rows:
        price = price_list_id = None
        try:
            r = resolve_price(company_id, v.pk, branch_id=branch_id, quantity=1, on_date=today)
            price, price_list_id = str(r.unit_price), r.price_list_id
        except ValidationFailure as e:
            if e.code != "no_price":
                raise
        pack_rows = []
        for pk in packs.get(v.pk, []):
            pp = None
            try:
                pr = resolve_price(company_id, v.pk, branch_id=branch_id, quantity=1, on_date=today, packaging_id=pk.packaging_id)
                pp = str(pr.unit_price)
            except ValidationFailure as e:
                if e.code != "no_price":
                    raise
            pack_rows.append({"id": pk.packaging_id, "name": pk.name, "code": pk.code, "factor": str(pk.factor), "barcode": pk.barcode,
                              "default": pk.default_sales, "price": pp})
        out.append({"id": v.pk, "allows_fraction": v.product.unit.allows_fraction, "packs": pack_rows, "sku": v.sku, "name": v.name, "product_name": v.product.name, "unit": v.product.unit.code,
                    "kind": v.product.kind, "vat_class": v.product.vat_class, "track_batches": v.product.track_batches, "track_expiry": v.product.track_expiry,
                    "is_active": v.is_active and v.product.is_active, "barcodes": sorted(b.code for b in v.barcodes.all()),
                    "price": price, "price_list_id": price_list_id})
    return out, (rows[-1].pk if more and rows else None)
