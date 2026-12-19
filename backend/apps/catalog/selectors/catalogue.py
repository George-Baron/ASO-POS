"""Catalogue reads. Everything is scoped to what the user may see."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from apps.catalog.models import Barcode, Batch, Variant, normalise_code
from apps.catalog.selectors.packaging import PackInfo, info_of


@dataclass
class ScanHit:
    variant: Variant
    pack_quantity: Decimal
    matched_on: str  # "barcode" or "sku"
    packaging: PackInfo | None = None  # set when the code is a pack's barcode


def resolve_scan(user, company_id: int, code: str) -> ScanHit | None:
    """What does a scanned or typed code mean? Barcodes first, then SKUs. Inactive items are returned (flagged) so
    the till can say "discontinued" instead of "unknown"."""
    code = normalise_code(code)
    if not code:
        return None
    bc = Barcode.objects.for_user(user).filter(company_id=company_id, code=code).select_related("variant__product__unit", "packaging__barcode", "packaging__variant__product__unit").first()
    if bc is not None:
        pk = getattr(bc, "packaging", None)
        return ScanHit(variant=bc.variant, pack_quantity=bc.pack_quantity, matched_on="barcode", packaging=info_of(pk) if pk is not None else None)
    v = Variant.objects.for_user(user).filter(company_id=company_id, sku=code.upper()).select_related("product").first()
    return ScanHit(variant=v, pack_quantity=Decimal(1), matched_on="sku") if v else None


def expiring_batches(user, company_id: int, *, today: date | None = None, within_days: int = 90):
    today = today or date.today()
    return (Batch.objects.for_user(user)
            .filter(company_id=company_id, is_active=True, expiry_on__gte=today, expiry_on__lte=today + timedelta(days=within_days))
            .select_related("variant__product").order_by("expiry_on", "batch_number"))


@dataclass(frozen=True)
class StockRules:
    variant_id: int
    company_id: int
    is_goods: bool
    track_batches: bool
    track_expiry: bool
    allow_negative: bool
    is_active: bool


def stock_rules(variant_ids) -> dict[int, StockRules]:
    """How the stock ledger must treat each variant (batch tracking, negative stock, goods vs service).
    Internal to services: no per-user scoping, the caller has already been authorised for the company."""
    rows = Variant.objects.unscoped().filter(pk__in=set(variant_ids)).select_related("product")
    return {v.pk: StockRules(v.pk, v.company_id, v.product.kind == "goods", v.product.track_batches,
                             v.product.track_expiry, v.product.allow_negative_stock, v.is_active and v.product.is_active)
            for v in rows}


def batch_variant_ids(batch_ids) -> dict[int, int]:
    """batch id -> its variant id (so the ledger can check a line's batch belongs to its variant)."""
    return dict(Batch.objects.unscoped().filter(pk__in=set(batch_ids)).values_list("pk", "variant_id"))


def variant_skus(variant_ids) -> dict[int, str]:
    return dict(Variant.objects.unscoped().filter(pk__in=set(variant_ids)).values_list("pk", "sku"))


@dataclass(frozen=True)
class BatchFact:
    id: int
    variant_id: int
    company_id: int
    batch_number: str
    expiry_on: date | None


def batch_facts(batch_ids) -> dict[int, BatchFact]:
    """Plain facts about batches for other modules (the stock ledger, holds, allocation). Internal: no per-user scoping."""
    return {b.pk: BatchFact(b.pk, b.variant_id, b.company_id, b.batch_number, b.expiry_on) for b in Batch.objects.unscoped().filter(pk__in=set(batch_ids))}


@dataclass(frozen=True)
class VariantCard:
    id: int
    sku: str
    name: str
    unit: str
    packagings: list[dict]


def variant_cards(variant_ids) -> dict[int, VariantCard]:
    out = {}
    for v in Variant.objects.unscoped().filter(pk__in=set(variant_ids)).select_related("product__unit"):
        packs = [{"id": p.pk, "name": p.name, "factor": f"{p.factor:f}"} for p in v.packagings.unscoped().filter(is_active=True)]
        out[v.pk] = VariantCard(v.pk, v.sku, v.product.name, v.product.unit.code if v.product.unit_id else "", packs)
    return out


def search_variant_ids(user, company_id: int, text: str, limit: int = 10) -> list[int]:
    from django.db.models import Q
    qs = Variant.objects.for_user(user).filter(company_id=company_id).filter(Q(product__name__icontains=text) | Q(sku__icontains=text))
    return list(qs.values_list("pk", flat=True)[:max(1, min(limit, 25))])
