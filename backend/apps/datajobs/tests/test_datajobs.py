"""Step 10 import/export jobs: row-level errors, safe rerun, permissions, formula-safe export."""
import pytest

from apps.catalog.models import Variant
from apps.catalog.services import catalogue as cat
from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.core.models import Role
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.customers.models import Customer
from apps.datajobs.models import ImportRowError
from apps.datajobs.services import exports, imports
from apps.purchasing.models import Supplier

pytestmark = pytest.mark.django_db


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("boss@x.com"), roles["admin"], company).user


def test_customers_import_reports_each_bad_row_and_rerun_creates_nothing_twice(boss, company):
    csv_ = b"name,phone,email\nAda,08031234567,ada@x.com\n,08030000000,\nBayo,08031234567,b@x.com\nChi,,chi@x.com\n"
    j = imports.run_import(actor=boss, company=company, kind="customers", filename="c.csv", content=csv_)
    assert (j.total, j.created_rows, j.skipped_rows, j.error_rows) == (4, 2, 1, 1)  # Ada + Chi created; Bayo has Ada's phone; row 3 has no name
    err = ImportRowError.objects.unscoped().get(job=j)
    assert err.row_no == 3 and err.code == "value_required"
    assert Customer.objects.unscoped().filter(company=company).count() == 2
    j2 = imports.run_import(actor=boss, company=company, kind="customers", filename="c.csv", content=csv_)
    assert j2.created_rows == 1 and j2.error_rows == 1  # only the phone-less row has no natural key to match, and it is the one reported as new
    assert Customer.objects.unscoped().filter(company=company, phone_normalised__isnull=False).count() == 1


def test_suppliers_and_products_import_with_natural_key_reruns(boss, company):
    cat.create_unit(actor=boss, company=company, code="pcs", name="Pieces")
    s = b"code,name,payment_terms_days\nsup1,Alpha,30\nSUP1,Dup,0\nsup2,Beta,x\n"
    j = imports.run_import(actor=boss, company=company, kind="suppliers", filename="s.csv", content=s)
    assert (j.created_rows, j.skipped_rows, j.error_rows) == (1, 1, 1)
    assert Supplier.objects.unscoped().get(company=company).code == "SUP1"
    again = imports.run_import(actor=boss, company=company, kind="suppliers", filename="s.csv", content=s)
    assert (again.created_rows, again.skipped_rows, again.error_rows) == (0, 2, 1)  # nothing twice; the bad row is reported again
    p = b"sku,name,unit_code\nA1,Apple,pcs\nB1,Bean,kg\na1,Again,pcs\n"
    j = imports.run_import(actor=boss, company=company, kind="products", filename="p.csv", content=p)
    assert (j.created_rows, j.skipped_rows, j.error_rows) == (1, 1, 1)
    assert ImportRowError.objects.unscoped().get(job=j).code == "unknown_unit"
    assert Variant.objects.unscoped().filter(company=company, sku="A1").count() == 1


def test_bad_files_are_refused_before_any_row_is_read(boss, company):
    for body, code in [(b"", "file_size"), (b"phone\n1\n", "missing_columns"), (b"\xff\xfe\x00bad", "bad_encoding")]:
        with pytest.raises(ValidationFailure) as e:
            imports.run_import(actor=boss, company=company, kind="customers", filename="x.csv", content=body)
        assert e.value.code == code
    with pytest.raises(ValidationFailure):
        imports.run_import(actor=boss, company=company, kind="payroll", filename="x.csv", content=b"a\n1")


def test_import_and_export_need_their_own_permissions_and_the_underlying_ones(boss, company, make_user, grant, api_as):
    only_import = grant(make_user("i@x.com"), Role.objects.create(name="Importer", permissions=["datajobs.import.run"]), company).user
    with pytest.raises(PermissionFailure):  # may run imports but may not create customers
        imports.run_import(actor=only_import, company=company, kind="customers", filename="c.csv", content=b"name\nZed\n")
    assert api_as(only_import).get(f"/api/v1/datajobs/export/?company={company.pk}&kind=customers").status_code == 403
    exporter = grant(make_user("e@x.com"), Role.objects.create(name="Exporter", permissions=["datajobs.export.run"]), company).user
    with pytest.raises(PermissionFailure):  # export permission alone does not reveal customers
        exports.export_csv(actor=exporter, company=company, kind="customers")


def test_export_neutralises_formulas_and_round_trips_through_the_api(boss, company, api_as):
    imports.run_import(actor=boss, company=company, kind="customers", filename="c.csv", content=b"name,phone\n=HYPERLINK(\"http://evil\"),08031112222\nNormal,\n")
    r = api_as(boss).get(f"/api/v1/datajobs/export/?company={company.pk}&kind=customers")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv")
    body = r.content.decode()
    assert "'=HYPERLINK" in body and "\n=HYPERLINK" not in body and "Normal" in body
    t = api_as(boss).get(f"/api/v1/datajobs/template/?company={company.pk}&kind=suppliers")
    assert t.content.decode().startswith("code,name")


def test_the_import_api_returns_the_job_and_its_row_errors(boss, company, api_as):
    from django.core.files.uploadedfile import SimpleUploadedFile
    c = api_as(boss)
    f = SimpleUploadedFile("c.csv", b"name,phone\nAda,08031234567\n,\n", content_type="text/csv")
    r = c.post("/api/v1/datajobs/imports/", {"company": company.pk, "kind": "customers", "file": f}, format="multipart")
    assert r.status_code == 201 and r.json()["created"] == 1 and r.json()["errors"] == 1
    errs = c.get(f"/api/v1/datajobs/imports/{r.json()['id']}/errors/").json()["results"]
    assert errs[0]["row"] == 3 and errs[0]["code"] == "value_required"
    assert c.get(f"/api/v1/datajobs/imports/?company={company.pk}").json()["results"][0]["filename"] == "c.csv"
