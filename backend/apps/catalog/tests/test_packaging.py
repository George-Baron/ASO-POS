"""Packaging (doc 28): packs of a variant with their own factor, barcode and permissions; exact conversion to base units."""

from decimal import Decimal as D

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.catalog.models import Barcode, Packaging, Variant
from apps.catalog.selectors import catalogue as sel
from apps.catalog.selectors import packaging as psel
from apps.catalog.services import catalogue as cat
from apps.catalog.services import packaging as svc
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def manager(make_user, roles, grant, company):
    return grant(make_user("pk@x.com"), roles["admin"], company).user


@pytest.fixture
def unit(company, manager):
    return cat.create_unit(actor=manager, company=company, code="pcs", name="Pieces")


@pytest.fixture
def v(company, manager, unit):
    return cat.create_product(actor=manager, company=company, name="Soap", unit=unit, sku="SOAP").default_variant()


def pack(manager, v, name="Carton", code="CTN", factor=144, **kw):
    return svc.create_packaging(actor=manager, variant=v, name=name, code=code, factor=factor, **kw)


# --- conversion -----------------------------------------------------------------------------------------
def test_carton_dozen_and_pack_convert_to_base_units(manager, v, company):
    c, d, p = pack(manager, v, "Carton", "CTN", 144), pack(manager, v, "Dozen", "DOZ", 12), pack(manager, v, "Pack of 6", "P6", 6)
    for packaging, qty, base in ((c, 1, 144), (d, 1, 12), (p, 1, 6), (c, "2.5", 360), (p, 3, 18)):
        info = psel.get_pack(company.pk, v.pk, packaging.pk)
        assert psel.to_base(D(str(qty)), info.factor) == D(base)


def test_no_packaging_means_the_base_unit_with_factor_one(company, v):
    info = psel.get_pack(company.pk, v.pk, None)
    assert info.is_base and info.factor == D(1) and info.packaging_id is None and info.name == "Pieces"
    assert psel.to_base(D("7"), info.factor) == D(7)


def test_a_pack_of_twelve_and_a_dozen_may_share_a_factor_but_are_separate_records(manager, v):
    a, b = pack(manager, v, "Pack of 12", "P12", 12), pack(manager, v, "Dozen", "DOZ", 12)
    assert a.pk != b.pk and a.factor == b.factor


def test_fractional_base_quantity_is_refused_when_the_unit_does_not_allow_it(company, manager, unit, v):
    unit.allows_fraction = False
    unit.save()
    half = pack(manager, v, "Half carton", "HALF", "0.5")
    info = psel.get_pack(company.pk, v.pk, half.pk)
    assert info.allows_fraction is False
    assert psel.to_base(D(4), info.factor, allow_fraction=info.allows_fraction) == D(2)
    with pytest.raises(ValidationFailure) as e:
        psel.to_base(D(3), info.factor, allow_fraction=info.allows_fraction)
    assert e.value.code == "fractional_base_quantity"


def test_a_base_quantity_needing_more_than_four_decimals_is_refused():
    with pytest.raises(ValidationFailure) as e:
        psel.to_base(D("0.0001"), D("0.0001"))
    assert e.value.code == "base_quantity_precision"


@settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(factor=st.decimals(min_value="0.0001", max_value="100000", places=4), qty=st.decimals(min_value="0.0001", max_value="10000", places=4))
def test_property_base_quantity_is_exactly_quantity_times_factor_or_refused(factor, qty):
    exact = qty * factor
    try:
        got = psel.to_base(qty, factor)
    except ValidationFailure as e:
        assert e.code == "base_quantity_precision" and exact != exact.quantize(D("0.0001"))
    else:
        assert got == exact and got == got.quantize(D("0.0001"))


# --- rules on the record --------------------------------------------------------------------------------
def test_factor_must_be_above_zero_and_a_number(manager, v):
    for bad in (0, "-1", "abc", "1.00001", "NaN"):
        with pytest.raises(ValidationFailure):
            pack(manager, v, "X", "X1", bad)


def test_codes_are_unique_per_company_ignoring_case(manager, v, company, unit):
    pack(manager, v, "Carton", "ctn", 144)
    other = cat.create_product(actor=manager, company=company, name="Oil", unit=unit, sku="OIL").default_variant()
    with pytest.raises(Conflict) as e:
        pack(manager, other, "Carton", "CTN", 12)
    assert e.value.code == "duplicate_packaging_code"


def test_a_packaging_barcode_cannot_repeat_a_product_barcode_or_sku_and_the_reverse(manager, v, company, unit):
    other = cat.create_product(actor=manager, company=company, name="Oil", unit=unit, sku="OIL").default_variant()
    cat.add_barcode(actor=manager, variant=other, code="5000")
    with pytest.raises(Conflict) as e:
        pack(manager, v, "Carton", "CTN", 144, barcode="5000")
    assert e.value.code == "duplicate_barcode"
    with pytest.raises(Conflict):
        pack(manager, v, "Carton", "CTN", 144, barcode="oil")  # another variant's SKU
    pack(manager, v, "Dozen", "DOZ", 12, barcode="6000")
    with pytest.raises(Conflict):
        cat.add_barcode(actor=manager, variant=other, code="6000")  # a product barcode cannot reuse a pack barcode
    with pytest.raises(Conflict):
        cat.create_product(actor=manager, company=company, name="New", unit=unit, sku="6000")  # nor can a SKU


def test_the_pack_barcode_is_a_catalog_barcode_that_carries_the_factor(manager, v):
    p = pack(manager, v, "Carton", "CTN", 144, barcode="7000")
    bc = Barcode.objects.unscoped().get(code="7000")
    assert p.barcode_id == bc.pk and bc.pack_quantity == 144 and bc.variant_id == v.pk
    svc.update_packaging(actor=manager, packaging=p, factor=100, reason="supplier changed the carton size")
    bc.refresh_from_db()
    assert bc.pack_quantity == 100


def test_scanning_a_pack_barcode_returns_the_variant_and_the_packaging(manager, v, company):
    p = pack(manager, v, "Carton", "CTN", 144, barcode="7000")
    hit = sel.resolve_scan(manager, company.pk, "7000")
    assert hit.variant.pk == v.pk and hit.pack_quantity == 144
    assert hit.packaging is not None and hit.packaging.packaging_id == p.pk and hit.packaging.name == "Carton"
    plain = sel.resolve_scan(manager, company.pk, "SOAP")
    assert plain.packaging is None


def test_only_one_default_sales_and_one_default_purchase_pack_per_variant(manager, v):
    a = pack(manager, v, "Carton", "CTN", 144, default_sales=True, default_purchase=True)
    b = pack(manager, v, "Dozen", "DOZ", 12, default_sales=True)
    a.refresh_from_db()
    assert b.default_sales and not a.default_sales and a.default_purchase


def test_a_default_cannot_be_a_pack_that_may_not_be_sold_or_bought(manager, v):
    with pytest.raises(ValidationFailure) as e:
        pack(manager, v, "Carton", "CTN", 144, sales_allowed=False, default_sales=True)
    assert e.value.code == "default_not_allowed"


def test_sales_and_purchase_permissions_on_a_pack_are_enforced_at_lookup(manager, v, company):
    buy_only = pack(manager, v, "Carton", "CTN", 144, sales_allowed=False)
    with pytest.raises(ValidationFailure) as e:
        psel.get_pack(company.pk, v.pk, buy_only.pk, usage="sales")
    assert e.value.code == "packaging_not_for_sale"
    assert psel.get_pack(company.pk, v.pk, buy_only.pk, usage="purchase").factor == 144
    sell_only = pack(manager, v, "Dozen", "DOZ", 12, purchase_allowed=False)
    with pytest.raises(ValidationFailure) as e:
        psel.get_pack(company.pk, v.pk, sell_only.pk, usage="purchase")
    assert e.value.code == "packaging_not_for_purchase"


def test_a_deactivated_pack_is_refused_for_new_documents_but_can_still_be_read(manager, v, company):
    p = pack(manager, v, "Carton", "CTN", 144)
    svc.set_active(actor=manager, packaging=p, active=False)
    with pytest.raises(ValidationFailure) as e:
        psel.get_pack(company.pk, v.pk, p.pk)
    assert e.value.code == "packaging_inactive"
    old = psel.get_pack(company.pk, v.pk, p.pk, allow_inactive=True)  # an old document still shows it
    assert old.name == "Carton" and old.factor == 144


def test_a_pack_of_another_variant_or_company_is_unknown(manager, v, company, unit):
    other = cat.create_product(actor=manager, company=company, name="Oil", unit=unit, sku="OIL").default_variant()
    p = pack(manager, other, "Carton", "CTN", 12)
    with pytest.raises(ValidationFailure) as e:
        psel.get_pack(company.pk, v.pk, p.pk)
    assert e.value.code == "unknown_packaging"
    with pytest.raises(ValidationFailure):
        psel.get_pack(company.pk + 999, other.pk, p.pk)


def test_only_someone_who_may_manage_products_can_create_or_change_packs(make_user, roles, grant, company, manager, v):
    viewer = grant(make_user("view@x.com"), roles["viewer"], company).user
    with pytest.raises(PermissionFailure):
        pack(viewer, v, "Carton", "CTN", 144)
    p = pack(manager, v, "Carton", "CTN", 144)
    with pytest.raises(PermissionFailure):
        svc.update_packaging(actor=viewer, packaging=p, name="Box")
    with pytest.raises(PermissionFailure):
        svc.set_active(actor=viewer, packaging=p, active=False)


def test_changing_a_factor_needs_a_reason_and_is_audited(manager, v):
    p = pack(manager, v, "Carton", "CTN", 144)
    with pytest.raises(ValidationFailure) as e:
        svc.update_packaging(actor=manager, packaging=p, factor=100)
    assert e.value.code == "reason_required"
    svc.update_packaging(actor=manager, packaging=p, factor=100, reason="supplier changed the carton size")
    ev = AuditEvent.objects.unscoped().filter(action="catalog.packaging.update").order_by("-id").first()
    assert ev is not None and "supplier changed" in str(ev.after) + str(ev.before)


def test_packs_listed_for_the_till_include_barcode_and_flags(manager, v):
    pack(manager, v, "Carton", "CTN", 144, barcode="7000", default_sales=True)
    pack(manager, v, "Dozen", "DOZ", 12, sales_allowed=False)
    out = psel.packs_for_variants([v.pk])
    assert [(p.name, p.barcode, p.factor, p.default_sales) for p in out[v.pk]] == [("Carton", "7000", D(144), True)]  # sale packs only by default
    assert len(psel.packs_for_variants([v.pk], usage=None)[v.pk]) == 2


def test_an_existing_barcode_with_a_pack_quantity_becomes_a_pack_in_the_backfill(manager, v, company):
    cat.add_barcode(actor=manager, variant=v, code="111")  # the ordinary one
    cat.add_barcode(actor=manager, variant=v, code="222", pack_quantity=12)  # an old-style pack barcode
    created = svc.backfill_from_barcodes(company_id=company.pk)
    assert created == 1
    p = Packaging.objects.unscoped().get(variant=v)
    assert p.factor == 12 and p.barcode.code == "222" and p.name == "Pack of 12"
    assert svc.backfill_from_barcodes(company_id=company.pk) == 0  # safe to run again
    assert Variant.objects.unscoped().count() == 1
