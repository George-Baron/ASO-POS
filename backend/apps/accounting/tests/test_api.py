
import pytest
from rest_framework.test import APIClient

from apps.accounting.models import JournalEntry
from apps.accounting.tests.conftest import *  # noqa: F401,F403
from apps.accounting.tests.conftest import cr, dr, sid  # noqa: F401

pytestmark = pytest.mark.django_db


def client(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


def test_import_trial_balance_and_reverse_over_http(boss, company, coa, period, post):
    c = client(boss)
    r = c.get(f"/api/v1/accounting/accounts/?company={company.pk}")
    assert r.status_code == 200
    e = post([dr(coa["1100"], "50"), cr(coa["4100"], "50")], source_type="sale", source_id=sid())
    r = c.get(f"/api/v1/accounting/trial-balance/?company={company.pk}&as_of=2026-11-30")
    assert r.status_code == 200 and r.json()["total_debit"] == r.json()["total_credit"]
    r = c.get(f"/api/v1/accounting/journal/{e.pk}/")
    assert r.status_code == 200 and len(r.json()["lines"]) == 2
    r = c.post(f"/api/v1/accounting/journal/{e.pk}/reverse/", {"reason": "void"}, format="json")
    assert r.status_code == 201 and r.json()["reverses"] == e.pk
    r = c.post(f"/api/v1/accounting/journal/{e.pk}/reverse/", {"reason": "again"}, format="json")
    assert r.status_code == 409
    assert JournalEntry.objects.unscoped().count() == 2


def test_chart_import_endpoint_and_bad_file(boss, company):
    c = client(boss)
    ok = c.post("/api/v1/accounting/accounts/import/", {"company": company.pk,
                "csv": "code,name,type\n1000,Assets,asset\n"}, format="json")
    assert ok.status_code == 200 and ok.json()["created"] == 1
    bad = c.post("/api/v1/accounting/accounts/import/", {"company": company.pk, "csv": "x,y\n1,2\n"}, format="json")
    assert bad.status_code == 400


def test_generate_year_and_close_reopen(boss, company):
    c = client(boss)
    r = c.post("/api/v1/accounting/periods/generate/", {"company": company.pk, "year": 2027}, format="json")
    assert r.status_code == 201 and len(r.json()) == 12
    pid = r.json()[0]["id"]
    assert c.post(f"/api/v1/accounting/periods/{pid}/close/").json()["status"] == "closed"
    assert c.post(f"/api/v1/accounting/periods/{pid}/reopen/", {}, format="json").status_code == 400
    assert c.post(f"/api/v1/accounting/periods/{pid}/reopen/", {"reason": "fix"}, format="json").json()["status"] == "open"
