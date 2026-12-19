"""Step 11 release check: reads real records, lists open items honestly, never returns a secret."""
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounting.models import ChartReview
from apps.core.models import BackupRun
from apps.core.tests.conftest import *  # noqa: F401,F403
from apps.reports.selectors import release

pytestmark = pytest.mark.django_db


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("boss@x.com"), roles["admin"], company).user


def by_key(company):
    return {i["key"]: i for i in release.checks(company.pk)}


def test_a_new_company_shows_everything_open_and_the_person_items_never_turn_ok(company, settings):
    settings.PAYSTACK_SECRET_KEY = ""
    k = by_key(company)
    assert k["chart_review"]["status"] == "open" and k["backup_drill"]["status"] == "open" and k["approval_limits"]["status"] == "open"
    assert all(k[x]["status"] == "person" for x in ("doc21", "devices", "uat"))
    s = release.summary(list(k.values()))
    assert s["ready"] is False and s["person"] == 3


def test_records_turn_items_ok_and_a_test_payment_key_stays_open_without_leaking(company, boss, settings):
    from datetime import date

    from django.utils import timezone
    ChartReview.objects.unscoped().create(company=company, reviewer_name="A. Accountant", reviewed_on=date(2026, 11, 1), recorded_by=boss)
    BackupRun.objects.create(file_name="aso-1.dump", status="ok", tested_at=timezone.now(), test_ok=True)
    settings.PAYSTACK_SECRET_KEY = "sk_test_SECRETSECRET"
    k = by_key(company)
    assert k["chart_review"]["status"] == "ok" and k["backup_drill"]["status"] == "ok"
    assert k["payment_provider"]["status"] == "open" and "TEST" in k["payment_provider"]["detail"]
    assert "SECRETSECRET" not in str(release.checks(company.pk))


def test_an_untested_backup_is_not_counted_and_host_problems_are_named(company, settings):
    BackupRun.objects.create(file_name="aso-2.dump", status="ok")
    settings.DEBUG = True
    k = by_key(company)
    assert k["backup_drill"]["status"] == "open" and "never been test-restored" in k["backup_drill"]["detail"]
    assert k["host_settings"]["status"] == "open" and "DEBUG is on" in k["host_settings"]["detail"]


def test_the_setup_admin_password_left_on_the_host_is_flagged(company, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "x")
    assert by_key(company)["bootstrap_password"]["status"] == "open"
    monkeypatch.delenv("BOOTSTRAP_ADMIN_PASSWORD")
    assert by_key(company)["bootstrap_password"]["status"] == "ok"


def test_strict_mode_fails_while_anything_is_open_and_the_api_needs_its_permission(company, boss, api_as, make_user, grant, capsys):
    with pytest.raises(CommandError):
        call_command("release_check", company=company.pk, strict=True)
    r = api_as(boss).get(f"/api/v1/reports/release-check/?company={company.pk}")
    assert r.status_code == 200 and r.json()["ready"] is False and len(r.json()["items"]) >= 10
    from apps.core.models import Role
    nobody = grant(make_user("n@x.com"), Role.objects.create(name="Plain", permissions=["reports.sales.view"]), company).user
    assert api_as(nobody).get(f"/api/v1/reports/release-check/?company={company.pk}").status_code == 403
