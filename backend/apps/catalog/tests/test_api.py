"""Catalogue REST API: permissions, scope, clean error codes, scan lookup."""

import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(admin_user):
    return admin_user


@pytest.fixture
def unit_id(api_as, admin, company):
    r = api_as(admin).post("/api/v1/units/", {"company": company.pk, "code": "pcs", "name": "Pieces"}, format="json")
    assert r.status_code == 201, r.content
    return r.json()["id"]


def new_product(c, company, unit_id, sku="SKU-1", **kw):
    return c.post("/api/v1/products/", {"company": company.pk, "name": "Paracetamol", "unit": unit_id, "sku": sku, **kw},
                  format="json")


def test_create_product_returns_default_variant(api_as, admin, company, unit_id):
    r = new_product(api_as(admin), company, unit_id, sku=" para-1 ")
    assert r.status_code == 201, r.content
    body = r.json()
    assert [v["sku"] for v in body["variants"]] == ["PARA-1"] and body["variants"][0]["is_default"]


def test_duplicate_sku_is_a_409_with_a_code(api_as, admin, company, unit_id):
    c = api_as(admin)
    assert new_product(c, company, unit_id).status_code == 201
    r = new_product(c, company, unit_id, sku="sku-1")
    assert r.status_code == 409 and r.json()["code"] == "duplicate_sku"


def test_duplicate_barcode_is_a_409(api_as, admin, company, unit_id):
    c = api_as(admin)
    a = new_product(c, company, unit_id, sku="A").json()["variants"][0]["id"]
    b = new_product(c, company, unit_id, sku="B").json()["variants"][0]["id"]
    assert c.post("/api/v1/barcodes/", {"variant": a, "code": "600111"}, format="json").status_code == 201
    r = c.post("/api/v1/barcodes/", {"variant": b, "code": "600111"}, format="json")
    assert r.status_code == 409 and r.json()["code"] == "duplicate_barcode"


def test_unit_and_kind_cannot_be_changed_after_creation(api_as, admin, company, unit_id):
    c = api_as(admin)
    pid = new_product(c, company, unit_id).json()["id"]
    r = c.patch(f"/api/v1/products/{pid}/", {"kind": "service"}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "immutable_field"
    assert c.patch(f"/api/v1/products/{pid}/", {"name": "New name"}, format="json").json()["name"] == "New name"


def test_scan_endpoint_resolves_and_404s(api_as, admin, company, unit_id):
    c = api_as(admin)
    v = new_product(c, company, unit_id, sku="SKU-7").json()["variants"][0]["id"]
    c.post("/api/v1/barcodes/", {"variant": v, "code": "4000", "pack_quantity": "6"}, format="json")
    hit = c.get("/api/v1/catalog/scan/", {"company": company.pk, "code": "4000"})
    assert hit.status_code == 200
    assert hit.json()["variant"] == v and hit.json()["matched_on"] == "barcode" and float(hit.json()["pack_quantity"]) == 6
    assert c.get("/api/v1/catalog/scan/", {"company": company.pk, "code": "sku-7"}).json()["matched_on"] == "sku"
    assert c.get("/api/v1/catalog/scan/", {"company": company.pk, "code": "zzz"}).status_code == 404


def test_search_by_name_sku_or_barcode(api_as, admin, company, unit_id):
    c = api_as(admin)
    new_product(c, company, unit_id, sku="AAA", name="Amoxicillin")
    v = new_product(c, company, unit_id, sku="BBB", name="Ibuprofen").json()["variants"][0]["id"]
    c.post("/api/v1/barcodes/", {"variant": v, "code": "9990"}, format="json")
    names = lambda q: [p["name"] for p in c.get("/api/v1/products/", {"q": q}).json()["results"]]  # noqa: E731
    assert names("amox") == ["Amoxicillin"] and names("bbb") == ["Ibuprofen"] and names("9990") == ["Ibuprofen"]


def test_branch_staff_can_read_but_not_write(api_as, admin, company, branch_a, unit_id, make_user, roles, grant):
    new_product(api_as(admin), company, unit_id)
    staff = make_user("s@x.com")
    grant(staff, roles["catalog_viewer"], company, branch_a)
    c = api_as(staff)
    assert c.get("/api/v1/products/").json()["count"] == 1
    r = new_product(c, company, unit_id, sku="NEW")
    assert r.status_code == 403


def test_other_companys_catalogue_is_invisible(api_as, admin, company, other_company, unit_id, platform_admin):
    c = api_as(platform_admin)
    u = c.post("/api/v1/units/", {"company": other_company.pk, "code": "kg", "name": "Kg"}, format="json").json()["id"]
    pid = new_product(c, other_company, u, sku="SECRET").json()["id"]
    mine = api_as(admin)
    assert mine.get("/api/v1/products/").json()["count"] == 0
    assert mine.get(f"/api/v1/products/{pid}/").status_code == 404


def test_batch_endpoints_and_expiry_validation(api_as, admin, company, unit_id):
    c = api_as(admin)
    v = new_product(c, company, unit_id, track_batches=True, track_expiry=True).json()["variants"][0]["id"]
    r = c.post("/api/v1/batches/", {"variant": v, "batch_number": "L1"}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "expiry_required"
    ok = c.post("/api/v1/batches/", {"variant": v, "batch_number": "L1", "expiry_on": "2027-01-31"}, format="json")
    assert ok.status_code == 201 and ok.json()["batch_number"] == "L1"
    dup = c.post("/api/v1/batches/", {"variant": v, "batch_number": "l1", "expiry_on": "2027-02-01"}, format="json")
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate_batch"


def test_anonymous_is_refused(api):
    assert api.get("/api/v1/products/").status_code in (401, 403)


def test_screens_send_is_active_on_create_and_it_is_accepted(api_as, admin, company, unit_id):
    """Regression: the setup screens post is_active with every create; that used to be a 500."""
    c = api_as(admin)
    for path, body in [("/api/v1/units/", {"code": "kg", "name": "Kilos"}), ("/api/v1/categories/", {"code": "gen", "name": "General"}),
                       ("/api/v1/brands/", {"name": "Acme"})]:
        r = c.post(path, {"company": company.pk, "is_active": True, **body}, format="json")
        assert r.status_code == 201, (path, r.content)
        assert r.json()["is_active"] is True
    assert new_product(c, company, unit_id, sku="ACT-1", is_active=True).status_code == 201


# --- packaging (doc 28) ---------------------------------------------------------------------------------
def test_packaging_api_create_list_edit_and_the_factor_needs_a_reason(api_as, admin, company, unit_id):
    c = api_as(admin)
    v = new_product(c, company, unit_id).json()["variants"][0]["id"]
    r = c.post("/api/v1/packagings/", {"variant": v, "name": "Carton", "code": "ctn", "factor": "12", "barcode": "7001"}, format="json")
    assert r.status_code == 201, r.content
    pack = r.json()
    assert pack["code"] == "ctn" and pack["factor"] == "12.0000" and pack["barcode_code"] == "7001"
    listed = c.get(f"/api/v1/packagings/?variant={v}").json()
    assert [p["id"] for p in (listed["results"] if isinstance(listed, dict) else listed)] == [pack["id"]]
    assert c.patch(f"/api/v1/packagings/{pack['id']}/", {"factor": "24"}, format="json").json()["code"] == "reason_required"
    ok = c.patch(f"/api/v1/packagings/{pack['id']}/", {"factor": "24", "reason": "supplier changed it"}, format="json")
    assert ok.status_code == 200 and ok.json()["factor"] == "24.0000"
    assert c.patch(f"/api/v1/packagings/{pack['id']}/", {"code": "X"}, format="json").json()["code"] == "immutable_field"
    off = c.patch(f"/api/v1/packagings/{pack['id']}/", {"is_active": False}, format="json")
    assert off.status_code == 200 and off.json()["is_active"] is False


def test_packaging_api_clean_error_codes_and_scan_returns_the_pack(api_as, admin, company, unit_id):
    c = api_as(admin)
    v = new_product(c, company, unit_id).json()["variants"][0]["id"]
    body = {"variant": v, "name": "Dozen", "code": "doz", "factor": "12", "barcode": "7002"}
    assert c.post("/api/v1/packagings/", body, format="json").status_code == 201
    dup = c.post("/api/v1/packagings/", {**body, "name": "Dozen 2", "barcode": "7003"}, format="json")
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate_packaging_code"
    assert c.post("/api/v1/packagings/", {**body, "code": "d2", "factor": "0"}, format="json").json()["code"] == "bad_factor"
    hit = c.get(f"/api/v1/catalog/scan/?company={company.pk}&code=7002").json()
    assert hit["variant"] == v and float(hit["pack_quantity"]) == 12


def test_packaging_needs_the_manage_permission(api_as, admin, company, unit_id, make_user):
    v = new_product(api_as(admin), company, unit_id).json()["variants"][0]["id"]
    r = api_as(make_user("nobody@x.com")).post("/api/v1/packagings/", {"variant": v, "name": "Box", "code": "bx", "factor": "6"}, format="json")
    assert r.status_code in (400, 403, 404)
