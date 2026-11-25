"""Catalogue (doc 16 step 2): products, variants, barcodes, batches; duplicates refused; scoped and audited."""

from datetime import date

import pytest
from django.db import IntegrityError, transaction

from apps.catalog.models import Barcode, Batch, Brand, Category, Product, Unit, Variant
from apps.catalog.selectors import catalogue as sel
from apps.catalog.services import catalogue as svc
from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def manager(make_user, roles, grant, company):
    return grant(make_user("cat@x.com"), roles["admin"], company).user


@pytest.fixture
def root(make_user):
    return make_user("root@x.com", is_superuser=True)  # platform admin: may act in every company


@pytest.fixture
def unit(company, manager):
    return svc.create_unit(actor=manager, company=company, code="pcs", name="Pieces")


def product(company, manager, unit, sku="SKU-1", name="Paracetamol 500mg", **kw):
    return svc.create_product(actor=manager, company=company, name=name, unit=unit, sku=sku, **kw)


# --- SKU rules ------------------------------------------------------------------------------------------
def test_creating_a_product_creates_its_default_variant_and_normalises_the_sku(company, manager, unit):
    p = product(company, manager, unit, sku="  para-500 ")
    v = Variant.objects.unscoped().get(product=p)
    assert v.sku == "PARA-500" and v.is_default


def test_duplicate_sku_is_refused_ignoring_case_and_spaces_and_leaves_nothing_behind(company, manager, unit):
    product(company, manager, unit, sku="SKU-1")
    with pytest.raises(Conflict) as exc:
        product(company, manager, unit, sku=" sku-1 ", name="Other")
    assert exc.value.code == "duplicate_sku"
    assert Product.objects.unscoped().count() == 1  # the failed attempt rolled back completely


def test_same_sku_is_fine_in_another_company(company, other_company, manager, root, unit):
    product(company, manager, unit)
    u2 = svc.create_unit(actor=root, company=other_company, code="pcs", name="Pieces")
    assert product(other_company, root, u2).pk


def test_blank_sku_is_refused(company, manager, unit):
    with pytest.raises(ValidationFailure):
        product(company, manager, unit, sku="   ")


def test_database_itself_refuses_a_duplicate_sku(company, manager, unit):
    p = product(company, manager, unit)
    with pytest.raises(IntegrityError), transaction.atomic():
        Variant.objects.unscoped().create(company=company, product=p, sku="SKU-1")


def test_additional_variants_have_their_own_unique_sku(company, manager, unit):
    p = product(company, manager, unit)
    v2 = svc.add_variant(actor=manager, product=p, sku="SKU-1-L", name="Large")
    assert not v2.is_default
    with pytest.raises(Conflict):
        svc.add_variant(actor=manager, product=p, sku="sku-1-l")


# --- barcodes -------------------------------------------------------------------------------------------
def test_barcode_is_unique_across_the_company_and_variants(company, manager, unit):
    a = product(company, manager, unit, sku="A")
    b = product(company, manager, unit, sku="B", name="B")
    svc.add_barcode(actor=manager, variant=a.default_variant(), code="6001234567890")
    with pytest.raises(Conflict) as exc:
        svc.add_barcode(actor=manager, variant=b.default_variant(), code=" 6001234567890 ")
    assert exc.value.code == "duplicate_barcode"


def test_same_barcode_allowed_in_another_company(company, other_company, manager, root, unit):
    a = product(company, manager, unit)
    u2 = svc.create_unit(actor=root, company=other_company, code="pcs", name="Pieces")
    b = product(other_company, root, u2)
    svc.add_barcode(actor=manager, variant=a.default_variant(), code="123")
    assert svc.add_barcode(actor=root, variant=b.default_variant(), code="123").pk


def test_a_scan_code_cannot_be_both_a_sku_and_someone_elses_barcode(company, manager, unit):
    a = product(company, manager, unit, sku="A")
    b = product(company, manager, unit, sku="12345", name="B")
    with pytest.raises(Conflict) as exc:
        svc.add_barcode(actor=manager, variant=a.default_variant(), code="12345")  # that is B's SKU
    assert exc.value.code == "scan_code_clash"
    svc.add_barcode(actor=manager, variant=a.default_variant(), code="999")
    with pytest.raises(Conflict) as exc:
        product(company, manager, unit, sku="999", name="C")  # that is A's barcode
    assert exc.value.code == "scan_code_clash"
    assert b.pk


def test_first_barcode_is_primary_and_primary_can_move(company, manager, unit):
    v = product(company, manager, unit).default_variant()
    b1 = svc.add_barcode(actor=manager, variant=v, code="111")
    b2 = svc.add_barcode(actor=manager, variant=v, code="222")
    assert b1.is_primary and not b2.is_primary
    svc.set_primary_barcode(actor=manager, barcode=b2)
    assert list(Barcode.objects.unscoped().filter(variant=v, is_primary=True).values_list("code", flat=True)) == ["222"]


def test_pack_quantity_must_be_positive(company, manager, unit):
    v = product(company, manager, unit).default_variant()
    with pytest.raises(ValidationFailure):
        svc.add_barcode(actor=manager, variant=v, code="9", pack_quantity=0)
    carton = svc.add_barcode(actor=manager, variant=v, code="10", pack_quantity=12)
    assert carton.pack_quantity == 12


def test_scan_resolves_barcode_then_sku_and_reports_pack_quantity(company, manager, unit):
    v = product(company, manager, unit, sku="SKU-9").default_variant()
    svc.add_barcode(actor=manager, variant=v, code="777", pack_quantity=6)
    hit = sel.resolve_scan(manager, company.pk, "777")
    assert (hit.variant.pk, hit.pack_quantity, hit.matched_on) == (v.pk, 6, "barcode")
    hit = sel.resolve_scan(manager, company.pk, "sku-9")
    assert (hit.variant.pk, hit.pack_quantity, hit.matched_on) == (v.pk, 1, "sku")
    assert sel.resolve_scan(manager, company.pk, "nope") is None


def test_a_deactivated_variant_still_reserves_its_codes(company, manager, unit):
    p = product(company, manager, unit, sku="OLD")
    v = p.default_variant()
    svc.add_barcode(actor=manager, variant=v, code="555")
    svc.set_variant_active(actor=manager, variant=v, active=False)
    with pytest.raises(Conflict):
        product(company, manager, unit, sku="OLD", name="reuse")
    assert sel.resolve_scan(manager, company.pk, "555").variant.is_active is False


# --- batches and expiry ---------------------------------------------------------------------------------
def test_batches_require_a_batch_tracked_product(company, manager, unit):
    v = product(company, manager, unit).default_variant()
    with pytest.raises(ValidationFailure) as exc:
        svc.create_batch(actor=manager, variant=v, batch_number="B1")
    assert exc.value.code == "not_batch_tracked"


def test_expiry_tracked_products_need_an_expiry_date(company, manager, unit):
    v = product(company, manager, unit, track_batches=True, track_expiry=True).default_variant()
    with pytest.raises(ValidationFailure) as exc:
        svc.create_batch(actor=manager, variant=v, batch_number="B1")
    assert exc.value.code == "expiry_required"
    b = svc.create_batch(actor=manager, variant=v, batch_number=" b1 ", expiry_on=date(2027, 6, 30))
    assert b.batch_number == "B1"


def test_expiry_tracking_without_batch_tracking_is_refused(company, manager, unit):
    with pytest.raises(ValidationFailure):
        product(company, manager, unit, track_batches=False, track_expiry=True)


def test_services_cannot_be_stock_tracked(company, manager, unit):
    with pytest.raises(ValidationFailure):
        product(company, manager, unit, kind="service", track_batches=True)


def test_duplicate_batch_number_per_variant_but_not_across_variants(company, manager, unit):
    a = product(company, manager, unit, sku="A", track_batches=True).default_variant()
    b = product(company, manager, unit, sku="B", name="B", track_batches=True).default_variant()
    svc.create_batch(actor=manager, variant=a, batch_number="L1")
    with pytest.raises(Conflict) as exc:
        svc.create_batch(actor=manager, variant=a, batch_number="l1")
    assert exc.value.code == "duplicate_batch"
    assert svc.create_batch(actor=manager, variant=b, batch_number="L1").pk


def test_expiry_cannot_precede_manufacture(company, manager, unit):
    v = product(company, manager, unit, track_batches=True).default_variant()
    with pytest.raises(ValidationFailure):
        svc.create_batch(actor=manager, variant=v, batch_number="X", manufactured_on=date(2026, 5, 1),
                         expiry_on=date(2026, 4, 1))


def test_batch_tracking_cannot_be_switched_off_once_batches_exist(company, manager, unit):
    p = product(company, manager, unit, track_batches=True)
    svc.create_batch(actor=manager, variant=p.default_variant(), batch_number="L1")
    with pytest.raises(ValidationFailure) as exc:
        svc.update_product(actor=manager, product=p, track_batches=False)
    assert exc.value.code == "batches_exist"


def test_expiring_soon_selector_orders_by_date_and_ignores_far_dates(company, manager, unit):
    v = product(company, manager, unit, track_batches=True, track_expiry=True).default_variant()
    for n, d in (("L3", date(2027, 1, 1)), ("L1", date(2026, 12, 1)), ("L2", date(2026, 12, 20))):
        svc.create_batch(actor=manager, variant=v, batch_number=n, expiry_on=d)
    got = sel.expiring_batches(manager, company.pk, today=date(2026, 11, 18), within_days=40)
    assert [b.batch_number for b in got] == ["L1", "L2"]


# --- categories, brands, units --------------------------------------------------------------------------
def test_category_tree_rules(company, other_company, manager, root):
    top = svc.create_category(actor=manager, company=company, code="MED", name="Medicines")
    child = svc.create_category(actor=manager, company=company, code="ANA", name="Analgesics", parent=top)
    with pytest.raises(Conflict):
        svc.create_category(actor=manager, company=company, code="med", name="dup")
    with pytest.raises(ValidationFailure):  # a category cannot become its own descendant
        svc.update_category(actor=manager, category=top, parent=child)
    foreign = svc.create_category(actor=root, company=other_company, code="X", name="X")
    with pytest.raises(ValidationFailure):
        svc.create_category(actor=manager, company=company, code="Y", name="Y", parent=foreign)


def test_brand_and_unit_names_are_unique_per_company(company, manager, unit):
    svc.create_brand(actor=manager, company=company, name="GSK")
    with pytest.raises(Conflict):
        svc.create_brand(actor=manager, company=company, name="gsk")
    with pytest.raises(Conflict):
        svc.create_unit(actor=manager, company=company, code="PCS", name="Pieces again")


def test_product_must_use_same_company_category_brand_and_unit(company, other_company, manager, root, unit):
    foreign_cat = svc.create_category(actor=root, company=other_company, code="F", name="F")
    with pytest.raises(ValidationFailure):
        product(company, manager, unit, category=foreign_cat)


# --- audit, permissions, scope --------------------------------------------------------------------------
def test_changes_are_audited_with_before_and_after(company, manager, unit):
    p = product(company, manager, unit)
    svc.update_product(actor=manager, product=p, name="Renamed")
    assert AuditEvent.objects.unscoped().filter(action="catalog.product.create", object_id=str(p.pk)).exists()
    ev = AuditEvent.objects.unscoped().get(action="catalog.product.update", object_id=str(p.pk))
    assert ev.before["name"] == "Paracetamol 500mg" and ev.after["name"] == "Renamed"
    assert AuditEvent.objects.unscoped().filter(action="catalog.variant.create").exists()


def test_managing_the_catalogue_needs_a_company_wide_permission(company, branch_a, make_user, roles, grant, unit, manager):
    clerk = grant(make_user("clerk@x.com"), roles["manager"], company, branch_a).user  # branch-scoped, no catalog perms
    with pytest.raises(PermissionFailure):
        product(company, clerk, unit)


def test_branch_staff_can_see_company_wide_products_but_other_companies_are_invisible(
        company, other_company, branch_a, make_user, roles, grant, manager, root, unit):
    p = product(company, manager, unit)
    u2 = svc.create_unit(actor=root, company=other_company, code="pcs", name="P")
    hidden = product(other_company, root, u2, sku="HIDDEN")
    staff = grant(make_user("staff@x.com"), roles["viewer"], company, branch_a).user
    seen = set(Product.objects.for_user(staff).values_list("pk", flat=True))
    assert p.pk in seen and hidden.pk not in seen
    assert Variant.objects.for_user(staff).filter(sku="HIDDEN").count() == 0
    assert Unit.objects.unscoped().count() == 2 and Brand.objects.unscoped().count() == 0 and Category.objects.unscoped().count() == 0
    assert Batch.objects.unscoped().count() == 0
