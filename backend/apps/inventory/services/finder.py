"""Product finder: scan or type, get packs, bins and availability. Nothing here can be edited."""

from __future__ import annotations

from apps.catalog.selectors import catalogue as catalog_sel
from apps.core.models import Branch
from apps.core.services import rbac
from apps.inventory.models import StockQuant
from apps.inventory.services import availability as av


def _row(v, branch: Branch, pack_quantity=None, matched="") -> dict:
    pos = av.position(branch.pk, v.id)
    bins = (StockQuant.objects.unscoped().filter(branch=branch, variant_id=v.id, quantity__gt=0).select_related("location", "batch").order_by("location__sort_order", "location__code"))
    return {"variant": v.id, "sku": v.sku, "name": v.name, "unit": v.unit, "matched_on": matched,
            "scanned_pack_quantity": f"{pack_quantity:f}" if pack_quantity is not None else None, "packagings": v.packagings,
            "bins": [{"location": q.location.code, "kind": q.location.kind, "batch": q.batch.batch_number if q.batch else "", "expiry_on": q.batch.expiry_on.isoformat() if q.batch and q.batch.expiry_on else None,
                      "quantity": f"{q.quantity:f}"} for q in bins],
            "availability": pos.as_dict()}


def find(*, actor, branch: Branch, query: str, limit: int = 10) -> list[dict]:
    rbac.require_perm(actor, "inventory.stock.view", branch.company_id, branch.pk)
    q = (query or "").strip()
    if not q:
        return []
    hit = catalog_sel.resolve_scan(actor, branch.company_id, q)
    if hit is not None:
        card = catalog_sel.variant_cards([hit.variant.pk])[hit.variant.pk]
        return [_row(card, branch, hit.pack_quantity, hit.matched_on)]
    cards = catalog_sel.variant_cards(catalog_sel.search_variant_ids(actor, branch.company_id, q, limit))
    return [_row(c, branch, None, "name") for c in cards.values()]
