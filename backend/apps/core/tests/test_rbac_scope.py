"""Acceptance criteria 3, 4 and 5: tenancy admin, permission enforcement, branch isolation."""

import pytest

from apps.core.exceptions import UnscopedAccessError, ValidationFailure
from apps.core.models import Branch, Company, StockLocation, Warehouse
from apps.core.services import rbac

pytestmark = pytest.mark.django_db


# --- criterion 3: admin creates the org structure and assigns scoped roles ----------------
def test_platform_admin_builds_org_structure_end_to_end(api_as, platform_admin, roles, make_user):
    c = api_as(platform_admin)
    org = c.post("/api/v1/organisations/", {"name": "Aso Group"}, format="json")
    assert org.status_code == 201, org.content
    co = c.post("/api/v1/companies/", {"organisation": org.json()["id"], "code": "AG", "name": "Aso Group Ltd"},
                format="json")
    assert co.status_code == 201, co.content
    assert co.json()["base_currency"] == "NGN"
    br = c.post("/api/v1/branches/", {"company": co.json()["id"], "code": "IKJ", "name": "Ikeja"}, format="json")
    assert br.status_code == 201, br.content
    wh = c.post("/api/v1/warehouses/", {"branch": br.json()["id"], "code": "MAIN", "name": "Main WH"}, format="json")
    assert wh.status_code == 201, wh.content
    assert wh.json()["company"] == co.json()["id"]  # company derived from the branch
    loc = c.post("/api/v1/locations/", {"warehouse": wh.json()["id"], "code": "A-01", "name": "Aisle 1"},
                 format="json")
    assert loc.status_code == 201, loc.content
    assert (loc.json()["company"], loc.json()["branch"]) == (co.json()["id"], br.json()["id"])

    staff = make_user("staff@example.com")
    a = c.post("/api/v1/role-assignments/", {"user": staff.pk, "role": roles["manager"].pk,
                                              "company": co.json()["id"], "branch": br.json()["id"]}, format="json")
    assert a.status_code == 201, a.content


def test_duplicate_codes_are_rejected_cleanly(api_as, admin_user, company, branch_a, wh_a):
    c = api_as(admin_user)
    r = c.post("/api/v1/branches/", {"company": company.pk, "code": "A", "name": "Dup"}, format="json")
    assert r.status_code == 400
    r = c.post("/api/v1/warehouses/", {"branch": branch_a.pk, "code": "WA", "name": "Dup"}, format="json")
    assert r.status_code in (400, 409)


def test_location_parent_must_share_warehouse(api_as, admin_user, company, branch_a, branch_b, wh_a, wh_b):
    c = api_as(admin_user)
    other = c.post("/api/v1/locations/", {"warehouse": wh_b.pk, "code": "X", "name": "X"}, format="json").json()
    r = c.post("/api/v1/locations/", {"warehouse": wh_a.pk, "parent": other["id"], "code": "Y", "name": "Y"},
               format="json")
    assert r.status_code == 400


def test_company_admin_cannot_create_companies_or_orgs(api_as, admin_user, org):
    c = api_as(admin_user)
    assert c.post("/api/v1/organisations/", {"name": "New"}, format="json").status_code == 403
    r = c.post("/api/v1/companies/", {"organisation": org.pk, "code": "N", "name": "N"}, format="json")
    assert r.status_code == 403


# --- criterion 4: no permission = no endpoint (the UI half is tested in the frontend suite) -----------
@pytest.mark.parametrize("method,url", [
    ("get", "/api/v1/warehouses/"), ("get", "/api/v1/audit-events/"), ("get", "/api/v1/users/"),
    ("get", "/api/v1/approval-policies/"), ("get", "/api/v1/number-sequences/"), ("get", "/api/v1/role-assignments/"),
    ("get", "/api/v1/invitations/"), ("get", "/api/v1/roles/"),
])
def test_user_without_permission_is_refused(api_as, make_user, roles, grant, company, method, url):
    u = make_user()
    grant(u, roles["mfa_role"] if False else roles["creator"], company)  # holds only approval.view/create
    assert getattr(api_as(u), method)(url).status_code == 403


def test_user_with_no_roles_at_all_is_refused_everywhere(api_as, make_user, company):
    u = make_user()
    c = api_as(u)
    for url in ("/api/v1/companies/", "/api/v1/branches/", "/api/v1/warehouses/", "/api/v1/approvals/"):
        assert c.get(url).status_code == 403


def test_anonymous_is_unauthenticated(api):
    assert api.get("/api/v1/companies/").status_code in (401, 403)
    assert api.get("/api/v1/auth/me/").status_code in (401, 403)


def test_view_permission_does_not_grant_manage(api_as, make_user, roles, grant, company, branch_a):
    u = make_user()
    grant(u, roles["viewer"], company)
    c = api_as(u)
    assert c.get("/api/v1/warehouses/").status_code == 200
    r = c.post("/api/v1/warehouses/", {"branch": branch_a.pk, "code": "N", "name": "N"}, format="json")
    assert r.status_code == 403


def test_wildcard_permissions(roles):
    from apps.core.permissions_catalogue import grants

    assert grants("*", "core.audit.view")
    assert grants("core.*", "core.audit.view")
    assert not grants("core.warehouse.*", "core.audit.view")
    assert grants("core.audit.view", "core.audit.view")


def test_unknown_permission_codes_rejected_in_roles(api_as, platform_admin):
    r = api_as(platform_admin).post("/api/v1/roles/", {"name": "Bad", "permissions": ["core.nope.fly"]}, format="json")
    assert r.status_code == 400


def test_only_platform_admin_defines_roles(api_as, admin_user):
    r = api_as(admin_user).post("/api/v1/roles/", {"name": "Sneaky", "permissions": ["*"]}, format="json")
    assert r.status_code == 403


def test_me_reports_scoped_permissions_for_ui(api_as, make_user, roles, grant, company, branch_a, branch_b):
    u = make_user()
    grant(u, roles["manager"], company, branch_a)
    me = api_as(u).get("/api/v1/auth/me/").json()
    assert {p["permission"] for p in me["permissions"]} >= {"core.warehouse.manage", "core.approval.create"}
    assert all(p["branch_id"] == branch_a.pk for p in me["permissions"])
    assert [b["id"] for c in me["companies"] for b in c["branches"]] == [branch_a.pk]  # no branch B in selector


# --- criterion 5: branch isolation through the API -------------------------------------------
@pytest.fixture
def branch_a_manager(make_user, roles, grant, company, branch_a):
    u = make_user("mgr-a@example.com")
    grant(u, roles["manager"], company, branch_a)
    return u


def test_branch_a_user_cannot_read_branch_b_data(api_as, branch_a_manager, wh_a, wh_b, branch_a, branch_b):
    c = api_as(branch_a_manager)
    ids = [w["id"] for w in c.get("/api/v1/warehouses/").json()["results"]]
    assert ids == [wh_a.pk]
    assert c.get(f"/api/v1/warehouses/{wh_a.pk}/").status_code == 200
    assert c.get(f"/api/v1/warehouses/{wh_b.pk}/").status_code == 404  # existence not revealed
    assert [b["id"] for b in c.get("/api/v1/branches/").json()["results"]] == [branch_a.pk]
    assert c.get(f"/api/v1/branches/{branch_b.pk}/").status_code == 404


def test_branch_a_user_cannot_write_to_branch_b(api_as, branch_a_manager, branch_b, wh_b, wh_a):
    c = api_as(branch_a_manager)
    r = c.post("/api/v1/warehouses/", {"branch": branch_b.pk, "code": "Z", "name": "Z"}, format="json")
    assert r.status_code in (400, 403)  # branch B is invisible to this user
    assert not Warehouse.objects.unscoped().filter(code="Z").exists()
    assert c.patch(f"/api/v1/warehouses/{wh_b.pk}/", {"name": "Hacked"}, format="json").status_code == 404
    wh_b.refresh_from_db()
    assert wh_b.name == "Warehouse B"
    # and cannot move own warehouse into branch B
    r = c.patch(f"/api/v1/warehouses/{wh_a.pk}/", {"branch": branch_b.pk}, format="json")
    assert r.status_code in (400, 403)
    wh_a.refresh_from_db()
    assert wh_a.branch_id != branch_b.pk


def test_company_wide_user_sees_all_branches_but_not_other_companies(api_as, make_user, roles, grant, company,
                                                                     other_company, branch_a, branch_b, wh_a, wh_b):
    foreign_branch = Branch.objects.unscoped().create(company=other_company, code="F", name="Foreign")
    Warehouse.objects.unscoped().create(company=other_company, branch=foreign_branch, code="WF", name="WF")
    u = make_user()
    grant(u, roles["viewer"], company)
    c = api_as(u)
    assert {w["code"] for w in c.get("/api/v1/warehouses/").json()["results"]} == {"WA", "WB"}
    assert {b["code"] for b in c.get("/api/v1/branches/").json()["results"]} == {"A", "B"}
    assert [x["code"] for x in c.get("/api/v1/companies/").json()["results"]] == ["ASO"]


def test_branch_user_sees_own_company_record_but_not_company_level_data(api_as, branch_a_manager, company):
    c = api_as(branch_a_manager)
    assert [x["id"] for x in c.get("/api/v1/companies/").json()["results"]] == [company.pk]


def test_role_assignments_and_audit_are_branch_scoped(api_as, make_user, roles, grant, company, branch_a, branch_b):
    from apps.core.services import audit

    audit.record(action="test.a", company_id=company.pk, branch_id=branch_a.pk)
    audit.record(action="test.b", company_id=company.pk, branch_id=branch_b.pk)
    audit.record(action="test.company", company_id=company.pk)
    auditor = roles["admin"].__class__.objects.create(name="BranchAuditor", permissions=["core.audit.view"])
    u = make_user()
    grant(u, auditor, company, branch_a)
    actions = {e["action"] for e in api_as(u).get("/api/v1/audit-events/").json()["results"]}
    assert "test.a" in actions and "test.b" not in actions and "test.company" not in actions


def test_branch_admin_cannot_assign_roles_in_other_branch(make_user, roles, grant, company, branch_a, branch_b):
    from apps.core.exceptions import PermissionFailure

    boss = make_user()
    grant(boss, roles["admin"], company, branch_a)
    target = make_user()
    rbac.assign_role(actor=boss, user=target, role=roles["viewer"], company=company, branch=branch_a)
    with pytest.raises(PermissionFailure):
        rbac.assign_role(actor=boss, user=target, role=roles["viewer"], company=company, branch=branch_b)
    with pytest.raises(PermissionFailure):  # company-wide needs a company-wide admin
        rbac.assign_role(actor=boss, user=target, role=roles["manager"], company=company)


def test_users_list_limited_to_scope(api_as, make_user, roles, grant, company, branch_a, branch_b):
    ua, ub = make_user("a@x.com"), make_user("b@x.com")
    grant(ua, roles["viewer"], company, branch_a)
    grant(ub, roles["viewer"], company, branch_b)
    viewer = roles["admin"].__class__.objects.create(name="UserViewer", permissions=["core.user.view"])
    boss = make_user("boss@x.com")
    grant(boss, viewer, company, branch_a)
    emails = {u["email"] for u in api_as(boss).get("/api/v1/users/").json()["results"]}
    assert emails == {"a@x.com", "boss@x.com"}


# --- scoped manager is the only path ---------------------------------------------------------------------
def test_scoped_models_refuse_unscoped_queries(company, branch_a):
    with pytest.raises(UnscopedAccessError):
        list(Branch.objects.all())
    with pytest.raises(UnscopedAccessError):
        Branch.objects.filter(code="A").exists()
    with pytest.raises(UnscopedAccessError):
        Branch.objects.count()
    with pytest.raises(UnscopedAccessError):
        Company.objects.get(pk=company.pk)
    with pytest.raises(UnscopedAccessError):
        StockLocation.objects.filter(code="x").update(name="y")
    assert Branch.objects.unscoped().count() == 1  # explicit opt-out works


def test_unscoped_opt_out_survives_chaining(branch_a):
    assert Branch.objects.unscoped().filter(code="A").order_by("id").exists()


# --- separation of duties on role assignment --------------------------------------------------------------
def test_incompatible_roles_cannot_be_held_together(make_user, roles, grant, company, platform_admin):
    rbac.add_incompatible_pair(actor=platform_admin, role_a=roles["creator"], role_b=roles["approver1"],
                               reason="maker-checker")
    boss = make_user()
    grant(boss, roles["admin"], company)
    target = make_user()
    rbac.assign_role(actor=boss, user=target, role=roles["creator"], company=company)
    with pytest.raises(ValidationFailure) as e:
        rbac.assign_role(actor=boss, user=target, role=roles["approver1"], company=company)
    assert e.value.code == "separation_of_duties"
    # order does not matter
    target2 = make_user()
    rbac.assign_role(actor=boss, user=target2, role=roles["approver1"], company=company)
    with pytest.raises(ValidationFailure):
        rbac.assign_role(actor=boss, user=target2, role=roles["creator"], company=company)


def test_incompatible_pair_api_is_platform_admin_only(api_as, admin_user, platform_admin, roles):
    body = {"role_a": roles["creator"].pk, "role_b": roles["approver1"].pk, "reason": "x"}
    assert api_as(admin_user).post("/api/v1/incompatible-roles/", body, format="json").status_code == 403
    assert api_as(platform_admin).post("/api/v1/incompatible-roles/", body, format="json").status_code == 201


def test_sod_checked_through_assignment_api(api_as, make_user, roles, grant, company, platform_admin):
    rbac.add_incompatible_pair(actor=platform_admin, role_a=roles["creator"], role_b=roles["approver1"])
    boss = make_user()
    grant(boss, roles["admin"], company)
    t = make_user()
    c = api_as(boss)
    ok = c.post("/api/v1/role-assignments/", {"user": t.pk, "role": roles["creator"].pk, "company": company.pk},
                format="json")
    assert ok.status_code == 201
    bad = c.post("/api/v1/role-assignments/", {"user": t.pk, "role": roles["approver1"].pk, "company": company.pk},
                 format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "separation_of_duties"


def test_revoking_assignment_removes_access(api_as, make_user, roles, grant, company, wh_a):
    u = make_user()
    a = grant(u, roles["viewer"], company)
    boss = make_user()
    grant(boss, roles["admin"], company)
    assert api_as(u).get("/api/v1/warehouses/").status_code == 200
    assert api_as(boss).delete(f"/api/v1/role-assignments/{a.pk}/").status_code == 204
    assert api_as(u).get("/api/v1/warehouses/").status_code == 403


# --- location kinds, scan barcode, ordering (Stage 1B setup) ---------------------------------------
def test_location_has_kind_barcode_and_sort_order(api_as, admin_user, wh_a):
    c = api_as(admin_user)
    r = c.post("/api/v1/locations/", {"warehouse": wh_a.pk, "code": "B-01", "name": "Bin 1", "kind": "bin",
                                      "barcode": "LOC-B-01", "sort_order": 5}, format="json")
    assert r.status_code == 201, r.content
    assert (r.json()["kind"], r.json()["barcode"], r.json()["sort_order"]) == ("bin", "LOC-B-01", 5)
    default = c.post("/api/v1/locations/", {"warehouse": wh_a.pk, "code": "Z", "name": "Z"}, format="json").json()
    assert default["kind"] == "bin" and default["barcode"] == ""


def test_location_kind_must_be_a_known_kind(api_as, admin_user, wh_a):
    r = api_as(admin_user).post("/api/v1/locations/", {"warehouse": wh_a.pk, "code": "Q", "name": "Q", "kind": "attic"},
                                format="json")
    assert r.status_code == 400


def test_location_barcodes_are_unique_within_a_company_when_set(api_as, admin_user, wh_a, wh_b):
    c = api_as(admin_user)
    ok = c.post("/api/v1/locations/", {"warehouse": wh_a.pk, "code": "1", "name": "1", "barcode": "X1"}, format="json")
    assert ok.status_code == 201, ok.content
    dup = c.post("/api/v1/locations/", {"warehouse": wh_b.pk, "code": "2", "name": "2", "barcode": "X1"}, format="json")
    assert dup.status_code in (400, 409)
    # blank barcodes never collide
    for code in ("3", "4"):
        assert c.post("/api/v1/locations/", {"warehouse": wh_a.pk, "code": code, "name": code}, format="json").status_code == 201
