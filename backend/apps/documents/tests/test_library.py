"""Step 10 document library: versions, access by role and branch, retention set by the company."""
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.core.exceptions import Conflict, NotFound, ValidationFailure
from apps.core.models import Role
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.documents.services import library as lib

pytestmark = pytest.mark.django_db


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("boss@x.com"), roles["admin"], company).user


def role(name, *perms):
    return Role.objects.create(name=name, permissions=list(perms))


def test_a_new_upload_is_a_new_version_and_nothing_is_overwritten(boss, company):
    d = lib.upload(actor=boss, company=company, title="Lease", category="Contracts", filename="lease.pdf", content=b"v1 text")
    d2 = lib.upload(actor=boss, company=company, title="Lease", category="Contracts", filename="lease-signed.pdf", content=b"v2 text", document=d, note="signed copy")
    assert d2.pk == d.pk and d2.current_version == 2
    assert bytes(lib.get_version(boss, d2, 1).content) == b"v1 text" and bytes(lib.get_version(boss, d2).content) == b"v2 text"


def test_unsafe_empty_and_oversize_files_are_refused(boss, company, settings):
    for name, body, code in [("run.exe", b"MZ", "file_type_refused"), ("a.pdf", b"", "file_empty")]:
        with pytest.raises(ValidationFailure) as e:
            lib.upload(actor=boss, company=company, title="x", category="x", filename=name, content=body)
        assert e.value.code == code
    lib.MAX_BYTES, old = 10, lib.MAX_BYTES
    try:
        with pytest.raises(ValidationFailure) as e:
            lib.upload(actor=boss, company=company, title="x", category="x", filename="a.pdf", content=b"x" * 11)
        assert e.value.code == "file_too_large"
    finally:
        lib.MAX_BYTES = old


def test_a_role_restricted_document_is_hidden_from_other_roles_and_does_not_exist_for_them(boss, company, make_user, grant):
    hr, other = role("HR", "documents.library.view"), role("Other", "documents.library.view")
    d = lib.upload(actor=boss, company=company, title="Salary letter", category="HR", filename="a.pdf", content=b"x", allowed_role_ids=[hr.pk])
    a, b = make_user("a@x.com"), make_user("b@x.com")
    grant(a, hr, company)
    grant(b, other, company)
    assert [x.pk for x in lib.visible_documents(a, company.pk)] == [d.pk] and lib.visible_documents(b, company.pk) == []
    with pytest.raises(NotFound):
        lib.get_version(b, d)


def test_a_branch_document_needs_the_permission_at_that_branch(boss, company, branch_a, make_user, grant):
    r = role("Doc viewer", "documents.library.view")
    d = lib.upload(actor=boss, company=company, title="Branch memo", category="Memos", filename="a.txt", content=b"x", branch=branch_a)
    elsewhere = make_user("e@x.com")
    grant(elsewhere, r, company, branch=None)
    assert [x.pk for x in lib.visible_documents(elsewhere, company.pk)] == [d.pk]  # company-wide role sees every branch
    from apps.core.models import Branch
    other = Branch.objects.create(company=company, code="B2", name="Second")
    only_b2 = make_user("b2@x.com")
    grant(only_b2, r, company, branch=other)
    assert lib.visible_documents(only_b2, company.pk) == []


def test_retention_blocks_deletion_until_the_date_the_company_set(boss, company):
    lib.save_retention_rule(actor=boss, company=company, category="Invoices", retain_days=30)
    d = lib.upload(actor=boss, company=company, title="INV", category="invoices", filename="a.pdf", content=b"x")
    assert d.retention_until == timezone.localdate() + timedelta(days=30)
    with pytest.raises(Conflict) as e:
        lib.delete(actor=boss, doc=d)
    assert e.value.code == "retention_active"
    type(d).objects.unscoped().filter(pk=d.pk).update(retention_until=timezone.localdate() - timedelta(days=1))
    d.refresh_from_db()
    assert lib.delete(actor=boss, doc=d).deleted_at and lib.visible_documents(boss, company.pk) == []
    free = lib.upload(actor=boss, company=company, title="n", category="Other", filename="a.pdf", content=b"x")
    assert free.retention_until is None  # no rule, no retention


def test_over_the_api(api_as, boss, company):
    a = api_as(boss)
    r = a.post("/api/v1/documents/", {"company": company.pk, "title": "Receipt", "category": "Receipts", "linked_type": "expense", "linked_id": "7",
                                       "file": SimpleUploadedFile("r.png", b"\x89PNG data")}, format="multipart")
    assert r.status_code == 201 and r.json()["linked_id"] == "7"
    listed = a.get(f"/api/v1/documents/?company={company.pk}&linked_type=expense&linked_id=7").json()["results"]
    assert len(listed) == 1
    dl = a.get(f"/api/v1/documents/{r.json()['id']}/download/")
    assert dl.status_code == 200 and dl["X-Content-Type-Options"] == "nosniff" and dl.content == b"\x89PNG data"
    assert a.post("/api/v1/documents/", {"company": company.pk, "title": "x", "category": "x", "file": SimpleUploadedFile("x.exe", b"MZ")}, format="multipart").status_code == 400


def test_downloads_cannot_be_sniffed_into_scripts(boss, company):
    d = lib.upload(actor=boss, company=company, title="t", category="c", filename="a.txt", content=b"<script>alert(1)</script>")
    from rest_framework.test import APIClient
    c = APIClient()
    c.force_login(boss)
    r = c.get(f"/api/v1/documents/{d.pk}/download/")
    assert r["X-Content-Type-Options"] == "nosniff" and "attachment" in r["Content-Disposition"]
