import re
import time

import pyotp
import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import AuditEvent, Invitation, User, UserSession
from apps.core.services import invitations, mfa

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db
LOGIN = "/api/v1/auth/login/"
ME = "/api/v1/auth/me/"


def login(client, email, password=PASSWORD, **extra):
    return client.post(LOGIN, {"email": email, "password": password, **extra}, format="json")


def test_login_logout_roundtrip(api, make_user):
    u = make_user("a@example.com")
    r = login(api, u.email)
    assert r.status_code == 200 and r.json()["email"] == "a@example.com"
    assert api.get(ME).status_code == 200
    assert UserSession.objects.filter(user=u, revoked_at__isnull=True).count() == 1
    assert api.post("/api/v1/auth/logout/").status_code == 204
    assert api.get(ME).status_code in (401, 403)
    assert AuditEvent.objects.unscoped().filter(action__in=["auth.login", "auth.logout"]).count() == 2


def test_bad_password_is_generic_and_audited(api, make_user):
    make_user("a@example.com")
    r = login(api, "a@example.com", "wrong-password-here")
    assert r.status_code == 401
    r2 = login(api, "nobody@example.com", "whatever-password-1")
    assert r2.status_code == 401 and r.json()["detail"] == r2.json()["detail"]
    assert AuditEvent.objects.unscoped().filter(action="auth.login_failed").count() == 2


def test_lockout_after_repeated_failures_even_with_correct_password(api, make_user, settings):
    settings.LOGIN_MAX_FAILURES = 3
    u = make_user("a@example.com")
    for _ in range(3):
        assert login(api, u.email, "wrong-password-here").status_code == 401
    r = login(api, u.email, PASSWORD)  # correct password, but locked
    assert r.status_code == 423 and r.json()["code"] == "account_locked"
    assert AuditEvent.objects.unscoped().filter(action="auth.locked").exists()
    u.refresh_from_db()
    assert u.locked_until is not None


def test_successful_login_resets_failure_counter(api, make_user):
    u = make_user("a@example.com")
    login(api, u.email, "wrong-password-here")
    assert login(api, u.email).status_code == 200
    u.refresh_from_db()
    assert u.failed_login_count == 0


def test_inactive_user_cannot_login(api, make_user):
    u = make_user("a@example.com", is_active=False)
    assert login(api, u.email).status_code == 401


def test_csrf_enforced_on_login_when_checks_on(make_user):
    make_user("a@example.com")
    c = APIClient(enforce_csrf_checks=True)
    assert login(c, "a@example.com").status_code == 403
    token = c.get("/api/v1/auth/csrf/").json()["csrf_token"]
    assert c.post(LOGIN, {"email": "a@example.com", "password": PASSWORD}, format="json",
                  HTTP_X_CSRFTOKEN=token).status_code == 200


# --- MFA ----------------------------------------------------------------------
def enrol(client):
    secret = client.post("/api/v1/auth/mfa/enrol/").json()["secret"]
    return secret


def test_mfa_enrol_login_replay_and_recovery(api, make_user):
    u = make_user("a@example.com")
    login(api, u.email)
    secret = enrol(api)
    u.refresh_from_db()
    assert secret not in u.mfa_pending_secret_encrypted  # encrypted at rest
    code = pyotp.TOTP(secret).now()
    r = api.post("/api/v1/auth/mfa/confirm/", {"code": code}, format="json")
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) == 10
    recovery = r.json()["recovery_codes"][0]
    api.post("/api/v1/auth/logout/")

    c = APIClient()
    r = login(c, u.email)  # password only -> must ask for a code
    assert r.status_code == 403 and r.json()["code"] == "mfa_required"
    assert c.get(ME).status_code in (401, 403)

    # the enrolment code was already consumed: replaying it must fail
    assert login(c, u.email, otp=code).status_code == 401

    # a fresh code from the next time step succeeds
    totp = pyotp.TOTP(secret)
    nxt = totp.at(int(time.time()) + 30)
    assert login(c, u.email, otp=nxt).status_code == 200
    c.post("/api/v1/auth/logout/")

    # recovery code works once
    assert login(c, u.email, recovery_code=recovery).status_code == 200
    c.post("/api/v1/auth/logout/")
    assert login(c, u.email, recovery_code=recovery).status_code == 401


def test_mfa_wrong_codes_count_toward_lockout(api, make_user, settings):
    settings.LOGIN_MAX_FAILURES = 2
    u = make_user("a@example.com")
    login(api, u.email)
    secret = enrol(api)
    api.post("/api/v1/auth/mfa/confirm/", {"code": pyotp.TOTP(secret).now()}, format="json")
    api.post("/api/v1/auth/logout/")
    c = APIClient()
    assert login(c, u.email, otp="000000").status_code == 401
    assert login(c, u.email, otp="000001").status_code == 401
    assert login(c, u.email, otp="000002").status_code == 423


def test_role_requiring_mfa_blocks_api_until_enrolled(api, make_user, roles, grant, company):
    u = make_user("a@example.com")
    grant(u, roles["mfa_role"], company)
    login(api, u.email)
    me = api.get(ME).json()
    assert me["mfa_enrolment_required"] is True
    assert api.get("/api/v1/branches/").status_code == 403  # blocked
    secret = enrol(api)
    api.post("/api/v1/auth/mfa/confirm/", {"code": pyotp.TOTP(secret).now()}, format="json")
    assert api.get("/api/v1/branches/").status_code == 200
    r = api.post("/api/v1/auth/mfa/disable/", {"password": PASSWORD}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "mfa_required_by_role"


def test_mfa_secret_not_in_audit_payloads(api, make_user):
    u = make_user("a@example.com")
    login(api, u.email)
    secret = enrol(api)
    api.post("/api/v1/auth/mfa/confirm/", {"code": pyotp.TOTP(secret).now()}, format="json")
    for e in AuditEvent.objects.unscoped().all():
        assert secret not in str(e.before) + str(e.after) + str(e.extra)


# --- sessions ---------------------------------------------------------------------
def test_sessions_listed_and_revocable(make_user):
    u = make_user("a@example.com")
    c1, c2 = APIClient(), APIClient()
    login(c1, u.email)
    login(c2, u.email)
    sessions = c1.get("/api/v1/auth/sessions/").json()["results"]
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    other = next(s for s in sessions if not s["current"])
    assert c1.delete(f"/api/v1/auth/sessions/{other['id']}/").status_code == 204
    assert c2.get(ME).status_code in (401, 403)  # revoked session no longer works
    assert c1.get(ME).status_code == 200


def test_cannot_revoke_someone_elses_session(make_user):
    a, b = make_user("a@example.com"), make_user("b@example.com")
    ca, cb = APIClient(), APIClient()
    login(ca, a.email)
    login(cb, b.email)
    sid = UserSession.objects.get(user=a).pk
    assert cb.delete(f"/api/v1/auth/sessions/{sid}/").status_code == 404


def test_password_change_revokes_other_sessions(make_user):
    u = make_user("a@example.com")
    c1, c2 = APIClient(), APIClient()
    login(c1, u.email)
    login(c2, u.email)
    r = c1.post("/api/v1/auth/password/", {"current_password": PASSWORD, "new_password": "a-brand-new-passphrase-42"},
                format="json")
    assert r.status_code == 204
    assert c2.get(ME).status_code in (401, 403)
    assert c1.get(ME).status_code == 200
    assert login(APIClient(), u.email, "a-brand-new-passphrase-42").status_code == 200


def test_password_change_rejects_weak_password(make_user):
    u = make_user("a@example.com")
    c = APIClient()
    login(c, u.email)
    r = c.post("/api/v1/auth/password/", {"current_password": PASSWORD, "new_password": "short"}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "weak_password"


# --- invitations ------------------------------------------------------------------------
def invite_payload(role, company, branch=None):
    return {"email": "New.Person@Example.com",
            "assignments": [{"role": role.pk, "company": company.pk, "branch": branch.pk if branch else None}]}


def test_signup_by_invitation_only_flow(api_as, admin_user, roles, company, branch_a):
    c = api_as(admin_user)
    r = c.post("/api/v1/invitations/", invite_payload(roles["viewer"], company, branch_a), format="json")
    assert r.status_code == 201, r.content
    assert "token" not in r.json()  # token only travels by email
    token = re.search(r"token=([\w-]+)", mail.outbox[0].body).group(1)

    anon = APIClient()
    r = anon.post("/api/v1/auth/accept-invitation/",
                  {"token": token, "password": "a-solid-passphrase-77", "full_name": "New Person"}, format="json")
    assert r.status_code == 201, r.content
    user = User.objects.get(email="new.person@example.com")  # normalised to lower-case
    assert user.assignments.unscoped().filter(branch=branch_a, role=roles["viewer"]).exists()
    # token is single-use
    r = anon.post("/api/v1/auth/accept-invitation/",
                  {"token": token, "password": "a-solid-passphrase-77", "full_name": "x"}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "invalid_invitation"
    assert login(APIClient(), "new.person@example.com", "a-solid-passphrase-77").status_code == 200


def test_invitation_token_stored_hashed(admin_user, roles, company):
    inv, token = invitations.invite(
        actor=admin_user, email="x@example.com",
        assignments=[{"role": roles["viewer"], "company": company, "branch": None}],
    )
    assert token not in inv.token_hash and len(inv.token_hash) == 64


def test_expired_and_revoked_invitations_rejected(admin_user, roles, company):
    from datetime import timedelta

    from django.utils import timezone

    from apps.core.exceptions import ValidationFailure

    inv, token = invitations.invite(actor=admin_user, email="x@example.com",
                                    assignments=[{"role": roles["viewer"], "company": company, "branch": None}])
    inv.expires_at = timezone.now() - timedelta(hours=1)
    inv.save()
    with pytest.raises(ValidationFailure):
        invitations.accept(token=token, password="a-solid-passphrase-77", full_name="X")
    inv2, token2 = invitations.invite(actor=admin_user, email="y@example.com",
                                      assignments=[{"role": roles["viewer"], "company": company, "branch": None}])
    invitations.revoke(actor=admin_user, invitation=inv2)
    with pytest.raises(ValidationFailure):
        invitations.accept(token=token2, password="a-solid-passphrase-77", full_name="Y")


def test_weak_password_rejected_on_signup(admin_user, roles, company):
    from apps.core.exceptions import ValidationFailure

    _, token = invitations.invite(actor=admin_user, email="x@example.com",
                                  assignments=[{"role": roles["viewer"], "company": company, "branch": None}])
    with pytest.raises(ValidationFailure) as e:
        invitations.accept(token=token, password="password", full_name="X")
    assert e.value.code == "weak_password"
    assert not User.objects.filter(email="x@example.com").exists()


def test_user_without_permission_cannot_invite(api_as, make_user, roles, grant, company):
    u = make_user()
    grant(u, roles["viewer"], company)
    r = api_as(u).post("/api/v1/invitations/", invite_payload(roles["viewer"], company), format="json")
    assert r.status_code == 403


def test_cannot_invite_into_scope_you_do_not_manage(api_as, make_user, roles, grant, company, branch_a, branch_b):
    inviter = make_user()
    mgr = roles["admin"]
    grant(inviter, mgr, company, branch_a)  # admin of Branch A only
    r = api_as(inviter).post("/api/v1/invitations/", invite_payload(roles["viewer"], company, branch_b), format="json")
    # Branch B is outside the inviter's scope: it is either invisible (400) or forbidden (403); never created.
    assert r.status_code in (400, 403)
    assert not Invitation.objects.exists()
    r = api_as(inviter).post("/api/v1/invitations/", invite_payload(roles["viewer"], company, branch_a), format="json")
    assert r.status_code == 201, r.content


def test_mfa_service_rejects_bad_confirm(make_user):
    from apps.core.exceptions import ValidationFailure

    u = make_user()
    mfa.begin_enrolment(user=u)
    with pytest.raises(ValidationFailure):
        mfa.confirm_enrolment(user=u, code="123456")


def test_invitation_response_shows_the_link_only_outside_production(api_as, admin_user, roles, company, settings):
    settings.IS_PROD = False
    r = api_as(admin_user).post("/api/v1/invitations/", invite_payload(roles["viewer"], company) | {"email": "dev1@example.com"}, format="json")
    assert r.status_code == 201 and "/accept-invite?token=" in r.json()["accept_link"]
    settings.IS_PROD = True
    r = api_as(admin_user).post("/api/v1/invitations/", invite_payload(roles["viewer"], company) | {"email": "prod1@example.com"}, format="json")
    assert r.status_code == 201 and "accept_link" not in r.json()
