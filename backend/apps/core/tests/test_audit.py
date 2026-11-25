"""Acceptance criterion 7: every create/update/approve is audited; audit rows are immutable at the database."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.context import RequestContext, reset_context, set_context
from apps.core.models import AuditEvent
from apps.core.services import audit

pytestmark = pytest.mark.django_db


def actions(**kw):
    return list(AuditEvent.objects.unscoped().filter(**kw).order_by("id").values_list("action", flat=True))


def test_api_create_and_update_write_audit_events(api_as, admin_user, company):
    c = api_as(admin_user)
    r = c.post("/api/v1/branches/", {"company": company.pk, "code": "N1", "name": "New"}, format="json")
    bid = r.json()["id"]
    c.patch(f"/api/v1/branches/{bid}/", {"name": "Renamed"}, format="json")
    ev = list(AuditEvent.objects.unscoped().filter(object_type="core.branch", object_id=str(bid)).order_by("id"))
    assert [e.action for e in ev] == ["branch.create", "branch.update"]
    assert ev[0].before is None and ev[0].after["name"] == "New"
    assert ev[1].before["name"] == "New" and ev[1].after["name"] == "Renamed"
    assert ev[1].actor_id == admin_user.pk and ev[1].actor_email == admin_user.email
    assert ev[1].company_id == company.pk and ev[1].branch_id == bid


@pytest.mark.parametrize("path,body,action", [
    ("/api/v1/organisations/", {"name": "Audited Org"}, "organisation.create"),
])
def test_platform_admin_creates_are_audited(api_as, platform_admin, path, body, action):
    assert api_as(platform_admin).post(path, body, format="json").status_code == 201
    assert action in actions()


def test_role_assignment_and_revocation_audited(api_as, admin_user, make_user, roles, company):
    c = api_as(admin_user)
    t = make_user()
    a = c.post("/api/v1/role-assignments/", {"user": t.pk, "role": roles["viewer"].pk, "company": company.pk},
               format="json").json()
    c.delete(f"/api/v1/role-assignments/{a['id']}/")
    assert actions(object_type="core.roleassignment") == ["roleassignment.create", "roleassignment.delete"]


def test_request_context_recorded_on_events(api_as, admin_user, company):
    c = api_as(admin_user)
    c.post("/api/v1/branches/", {"company": company.pk, "code": "R1", "name": "Ctx"}, format="json",
           HTTP_X_REQUEST_ID="req-abc-123", HTTP_X_TERMINAL_ID="TERM-07")
    e = AuditEvent.objects.unscoped().get(action="branch.create")
    assert e.request_id == "req-abc-123" and e.terminal_id == "TERM-07"
    assert e.ip is not None


def test_service_called_outside_http_is_still_audited(admin_user, company):
    token = set_context(RequestContext(request_id="job-1"))
    try:
        audit.record(action="job.test", actor=admin_user, company_id=company.pk)
    finally:
        reset_context(token)
    assert AuditEvent.objects.unscoped().get(action="job.test").request_id == "job-1"


def test_sensitive_fields_never_audited(make_user):
    u = make_user("s@x.com")
    snap = audit.snapshot(u)
    for k in ("password", "mfa_secret_encrypted", "mfa_recovery_hashes", "mfa_pending_secret_encrypted"):
        assert k not in snap


# --- immutability ---------------------------------------------------------------------------------------------
@pytest.fixture
def event():
    return audit.record(action="seed.event", company_id=None)


def test_orm_update_of_audit_row_fails(event):
    event.action = "tampered"
    with pytest.raises(DatabaseError), transaction.atomic():
        event.save()


def test_orm_queryset_update_and_delete_fail(event):
    with pytest.raises(DatabaseError), transaction.atomic():
        AuditEvent.objects.unscoped().filter(pk=event.pk).update(action="x")
    with pytest.raises(DatabaseError), transaction.atomic():
        AuditEvent.objects.unscoped().filter(pk=event.pk).delete()


def test_raw_sql_update_and_delete_fail(event):
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE core_auditevent SET action = 'x' WHERE id = %s", [event.pk])
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic(), connection.cursor() as cur:
        cur.execute("DELETE FROM core_auditevent")
    assert AuditEvent.objects.unscoped().filter(pk=event.pk, action="seed.event").exists()


def test_insert_still_allowed(event):
    assert audit.record(action="another").pk > event.pk


def test_audit_endpoint_requires_permission_and_is_read_only(api_as, admin_user, make_user, roles, grant, company):
    u = make_user()
    grant(u, roles["viewer"], company)
    assert api_as(u).get("/api/v1/audit-events/").status_code == 403
    c = api_as(admin_user)
    assert c.get("/api/v1/audit-events/").status_code == 200
    # Unmapped actions fail closed (403) before DRF reaches its 405; either way the write is refused.
    assert c.post("/api/v1/audit-events/", {}, format="json").status_code in (403, 405)
    ev = audit.record(action="seed.for.delete", company_id=company.pk)
    assert c.delete(f"/api/v1/audit-events/{ev.pk}/").status_code in (403, 405)
    assert AuditEvent.objects.unscoped().filter(pk=ev.pk).exists()
