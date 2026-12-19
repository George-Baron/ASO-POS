"""Step 4: temporary and delegated access, closing a branch, unlock, access review, role history, backups."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent, Role, RoleAssignment
from apps.core.services import admin_ops, backups, rbac

pytestmark = pytest.mark.django_db


def soon(days=3):
    return timezone.now() + timedelta(days=days)


# ---- temporary and delegated access -----------------------------------------------------------
def test_temporary_access_works_then_stops_at_the_end_time(make_user, roles, company, admin_user):
    u = make_user("temp@example.com")
    a = rbac.assign_role(actor=admin_user, user=u, role=roles["viewer"], company=company, expires_at=soon(1), reason="cover")
    rbac.invalidate(u)
    assert rbac.has_perm(u, "core.branch.view", company.pk)
    RoleAssignment.objects.unscoped().filter(pk=a.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    rbac.invalidate(u)
    assert not rbac.has_perm(u, "core.branch.view", company.pk)
    assert RoleAssignment.objects.unscoped().filter(pk=a.pk).exists()  # kept as history


def test_expiry_must_be_in_the_future(make_user, roles, company, admin_user):
    with pytest.raises(ValidationFailure) as e:
        rbac.assign_role(actor=admin_user, user=make_user(), role=roles["viewer"], company=company, expires_at=timezone.now() - timedelta(days=1))
    assert e.value.code == "bad_expiry"


def test_delegation_is_limited_to_what_the_lender_holds(make_user, roles, company, admin_user, grant):
    lender, friend = make_user("lender@example.com"), make_user("friend@example.com")
    lend = Role.objects.create(name="Lender", permissions=["core.assignment.delegate", "core.branch.view"])
    grant(lender, lend, company)
    # allowed: lend a role made only of permissions the lender holds
    ok = rbac.delegate_role(actor=lender, user=friend, role=roles["viewer"].__class__.objects.create(name="Small", permissions=["core.branch.view"]),
                            company=company, branch=None, expires_at=soon(), reason="holiday cover")
    assert ok.delegated_by_id == lender.pk and ok.expires_at
    # refused: manager role holds permissions the lender does not
    with pytest.raises(PermissionFailure) as e:
        rbac.delegate_role(actor=lender, user=friend, role=roles["manager"], company=company, branch=None, expires_at=soon(), reason="x")
    assert e.value.code == "delegation_exceeds_holder"


def test_delegation_needs_reason_end_date_and_a_sane_length(make_user, roles, company, admin_user):
    f = make_user()
    for kw, code in (({"reason": " ", "expires_at": soon()}, "reason_required"), ({"reason": "r", "expires_at": None}, "expiry_required"),
                     ({"reason": "r", "expires_at": soon(200)}, "expiry_too_long")):
        with pytest.raises(ValidationFailure) as e:
            rbac.delegate_role(actor=admin_user, user=f, role=roles["viewer"], company=company, branch=None, **kw)
        assert e.value.code == code
    with pytest.raises(ValidationFailure) as e:
        rbac.delegate_role(actor=admin_user, user=admin_user, role=roles["viewer"], company=company, branch=None, expires_at=soon(), reason="r")
    assert e.value.code == "self_delegation"


def test_delegate_endpoint_and_it_is_audited(api_as, admin_user, make_user, roles, company):
    f = make_user("cover@example.com")
    r = api_as(admin_user).post("/api/v1/role-assignments/delegate/", {"user": f.pk, "role": roles["viewer"].pk, "company": company.pk,
                                "expires_at": soon().isoformat(), "reason": "leave"}, format="json")
    assert r.status_code == 201, r.content
    assert AuditEvent.objects.unscoped().filter(action="roleassignment.delegate").exists()


def test_a_person_without_the_delegate_permission_is_refused(api_as, make_user, roles, company):
    u, f = make_user("plain@example.com"), make_user("f@example.com")
    RoleAssignment.objects.unscoped().create(user=u, role=roles["viewer"], company=company)
    r = api_as(u).post("/api/v1/role-assignments/delegate/", {"user": f.pk, "role": roles["viewer"].pk, "company": company.pk,
                       "expires_at": soon().isoformat(), "reason": "x"}, format="json")
    assert r.status_code == 403


# ---- branches ---------------------------------------------------------------------------------
def test_closing_a_branch_needs_a_reason_and_keeps_history(admin_user, branch_a, branch_b, api_as):
    c = api_as(admin_user)
    assert c.post(f"/api/v1/branches/{branch_a.pk}/close/", {"reason": " "}, format="json").status_code == 400
    r = c.post(f"/api/v1/branches/{branch_a.pk}/close/", {"reason": "lease ended"}, format="json")
    assert r.status_code == 200 and r.json()["is_active"] is False
    branch_a.refresh_from_db()
    assert branch_a.closed_reason == "lease ended"
    assert AuditEvent.objects.unscoped().filter(action="branch.close", object_id=str(branch_a.pk)).exists()
    assert c.post(f"/api/v1/branches/{branch_a.pk}/close/", {"reason": "again"}, format="json").status_code == 409
    assert c.post(f"/api/v1/branches/{branch_a.pk}/reopen/", {"reason": "new lease"}, format="json").status_code == 200


def test_branch_active_flag_cannot_be_edited_directly(admin_user, branch_a, api_as):
    api_as(admin_user).patch(f"/api/v1/branches/{branch_a.pk}/", {"is_active": False}, format="json")
    branch_a.refresh_from_db()
    assert branch_a.is_active is True


def test_closed_branch_refuses_writes_but_reads_still_work(admin_user, branch_a, company):
    rbac.require_perm(admin_user, "inventory.stock.post", company.pk, branch_a.pk)
    admin_ops.close_branch(actor=admin_user, branch=branch_a, reason="closed")
    with pytest.raises(PermissionFailure) as e:
        rbac.require_perm(admin_user, "inventory.stock.post", company.pk, branch_a.pk)
    assert e.value.code == "branch_closed"
    rbac.require_perm(admin_user, "inventory.stock.view", company.pk, branch_a.pk)
    rbac.require_perm(admin_user, "core.branch.manage", company.pk, branch_a.pk)  # can still be reopened


def test_user_outside_a_branch_is_refused_that_branchs_data_by_the_api(api_as, make_user, roles, company, branch_a, branch_b, wh_a, wh_b, grant):
    u = make_user("a-only@example.com")
    grant(u, roles["manager"], company, branch_a)
    c = api_as(u)
    ids = [w["id"] for w in c.get("/api/v1/warehouses/").json()["results"]]
    assert wh_a.pk in ids and wh_b.pk not in ids
    assert c.get(f"/api/v1/warehouses/{wh_b.pk}/").status_code == 404
    assert c.patch(f"/api/v1/warehouses/{wh_b.pk}/", {"name": "x"}, format="json").status_code in (403, 404)


# ---- sessions, review, history ------------------------------------------------------------------
def test_admin_unlocks_a_locked_user(admin_user, make_user, company, roles, grant, api_as):
    u = make_user("locked@example.com")
    grant(u, roles["viewer"], company)
    u.failed_login_count, u.locked_until = 5, timezone.now() + timedelta(minutes=30)
    u.save()
    r = api_as(admin_user).post(f"/api/v1/users/{u.pk}/unlock/")
    assert r.status_code == 200
    u.refresh_from_db()
    assert u.locked_until is None and u.failed_login_count == 0


def test_unlock_refused_without_permission_or_scope(make_user, roles, company, other_company, grant, api_as):
    a, victim = make_user("a@example.com"), make_user("v@example.com")
    grant(a, roles["viewer"], company)
    grant(victim, roles["viewer"], company)
    assert api_as(a).post(f"/api/v1/users/{victim.pk}/unlock/").status_code == 403


def test_access_review_lists_roles_expiry_and_delegation(admin_user, make_user, roles, company, api_as):
    f = make_user("rev@example.com")
    rbac.delegate_role(actor=admin_user, user=f, role=roles["viewer"], company=company, branch=None, expires_at=soon(), reason="cover")
    rows = api_as(admin_user).get(f"/api/v1/access-review/?company={company.pk}").json()["results"]
    mine = next(r for r in rows if r["email"] == "rev@example.com")
    assert mine["roles"][0]["temporary"] and mine["roles"][0]["delegated_by"] == "admin@example.com"


def test_access_review_needs_its_permission(make_user, roles, company, grant, api_as):
    u = make_user("nope@example.com")
    grant(u, roles["viewer"], company)
    assert api_as(u).get(f"/api/v1/access-review/?company={company.pk}").status_code == 403


def test_role_history_shows_what_was_added_and_removed(platform_admin, roles, api_as):
    c = api_as(platform_admin)
    rid = roles["viewer"].pk
    r = c.patch(f"/api/v1/roles/{rid}/", {"permissions": ["core.branch.view", "core.audit.view"]}, format="json")
    assert r.status_code == 200, r.content
    h = c.get(f"/api/v1/roles/{rid}/history/").json()["results"]
    assert h and "core.audit.view" in h[0]["added"] and "core.warehouse.view" in h[0]["removed"]


# ---- backups ----------------------------------------------------------------------------------
@pytest.fixture
def bk(settings, tmp_path):
    settings.BACKUP_DIR = str(tmp_path)
    return tmp_path


@pytest.fixture
def second_admin(make_user, roles, grant, company):
    u = make_user("admin2@example.com")
    grant(u, roles["admin"], company)
    return u


def test_backup_then_test_restore_on_a_copy_works_and_is_logged(admin_user, bk):
    run = backups.run_backup(actor=admin_user)
    assert run.status == "ok" and run.size_bytes > 0 and len(run.sha256) == 64
    assert run.tested_at is None  # never tested until it is
    run = backups.verify_restore(actor=admin_user, backup=run)
    assert run.test_ok is True and run.tested_at, run.test_result
    assert AuditEvent.objects.unscoped().filter(action="backup.test_ok", object_id=str(run.pk)).exists()


def test_a_tampered_backup_fails_its_test(admin_user, bk):
    run = backups.run_backup(actor=admin_user)
    (bk / run.file_name).write_bytes((bk / run.file_name).read_bytes() + b"x")
    assert backups.verify_restore(actor=admin_user, backup=run).test_ok is False


def test_restore_needs_a_reason_and_a_different_approver(admin_user, second_admin, bk):
    run = backups.run_backup(actor=admin_user)
    with pytest.raises(ValidationFailure):
        backups.request_restore(actor=admin_user, backup=run, reason=" ")
    req = backups.request_restore(actor=admin_user, backup=run, reason="data lost")
    with pytest.raises(PermissionFailure) as e:
        backups.decide_restore(actor=admin_user, request=req, approve=True)
    assert e.value.code == "sod_creator"
    assert backups.decide_restore(actor=second_admin, request=req, approve=True).status == "approved"


def test_an_unapproved_restore_does_not_run_and_the_live_database_is_protected(admin_user, second_admin, bk, settings):
    run = backups.run_backup(actor=admin_user)
    req = backups.request_restore(actor=admin_user, backup=run, reason="r")
    with pytest.raises(PermissionFailure) as e:
        backups.restore_into(request=req, target_db="aso_copy_x")
    assert e.value.code == "not_approved"
    backups.decide_restore(actor=second_admin, request=req, approve=True)
    with pytest.raises(ValidationFailure) as e2:
        backups.restore_into(request=req, target_db=settings.DATABASES["default"]["NAME"])
    assert e2.value.code == "live_database"


def test_approved_restore_into_a_copy_works(admin_user, second_admin, bk):
    import subprocess
    run = backups.run_backup(actor=admin_user)
    req = backups.request_restore(actor=admin_user, backup=run, reason="drill")
    backups.decide_restore(actor=second_admin, request=req, approve=True)
    name = "aso_restore_drill_copy"
    try:
        backups.restore_into(request=req, target_db=name)
        req.refresh_from_db()
        assert req.status == "done"
    finally:
        subprocess.run(["dropdb", "--if-exists", *backups._conn_args()[:6], name], env=backups._env(), capture_output=True)


def test_backup_endpoints_need_permission(api_as, make_user, roles, company, grant, admin_user, bk):
    u = make_user("viewer@example.com")
    grant(u, roles["viewer"], company)
    assert api_as(u).get("/api/v1/backups/").status_code == 403
    assert api_as(u).post("/api/v1/backups/").status_code == 403
    c = api_as(admin_user)
    assert c.post("/api/v1/backups/").status_code == 201
    st = c.get("/api/v1/system/status/").json()
    assert st["never_tested"] is True and st["email_provider_connected"] is False
