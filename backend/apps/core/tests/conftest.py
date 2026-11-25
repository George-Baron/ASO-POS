import pytest
from rest_framework.test import APIClient

from apps.core.models import (
    Branch,
    Company,
    Organisation,
    Role,
    RoleAssignment,
    User,
    Warehouse,
)

PASSWORD = "correct-horse-battery-9"


@pytest.fixture
def make_user(db):
    counter = {"n": 0}

    def _make(email=None, **kw):
        counter["n"] += 1
        email = email or f"user{counter['n']}@example.com"
        return User.objects.create_user(email, kw.pop("password", PASSWORD), full_name=kw.pop("full_name", email), **kw)

    return _make


@pytest.fixture
def grant(db):
    def _grant(user, role, company, branch=None):
        return RoleAssignment.objects.unscoped().create(user=user, role=role, company=company, branch=branch)

    return _grant


@pytest.fixture
def roles(db):
    """Test roles. 'Admin' has every permission but no MFA requirement so tests stay simple."""
    mk = Role.objects.create
    return {
        "admin": mk(name="Admin", permissions=["*"]),
        "viewer": mk(name="Viewer", permissions=["core.warehouse.view", "core.branch.view", "core.company.view",
                                                  "core.approval.view", "core.location.view"]),
        "manager": mk(name="Manager", permissions=["core.warehouse.view", "core.warehouse.manage", "core.branch.view",
                                                    "core.company.view", "core.approval.view", "core.approval.create",
                                                    "core.location.view", "core.location.manage"]),
        "stock_poster": mk(name="StockPoster", permissions=["inventory.stock.post", "inventory.stock.view"]),
        "journal_poster": mk(name="JournalPoster", permissions=["accounting.journal.post", "accounting.journal.view"]),
        "catalog_viewer": mk(name="CatalogViewer", permissions=["catalog.product.view", "catalog.category.view",
                                                                 "catalog.batch.view"]),
        "approver1": mk(name="Approver1", permissions=["core.approval.view", "core.approval.decide"]),
        "approver2": mk(name="Approver2", permissions=["core.approval.view", "core.approval.decide"]),
        "creator": mk(name="Creator", permissions=["core.approval.view", "core.approval.create"]),
        "mfa_role": mk(name="MfaRole", permissions=["core.branch.view"], requires_mfa=True),
    }


@pytest.fixture
def org(db):
    return Organisation.objects.unscoped().create(name="Aso Holdings")


@pytest.fixture
def company(org):
    return Company.objects.unscoped().create(organisation=org, code="ASO", name="Aso Retail Ltd")


@pytest.fixture
def other_company(org):
    return Company.objects.unscoped().create(organisation=org, code="OTH", name="Other Ltd")


@pytest.fixture
def branch_a(company):
    return Branch.objects.unscoped().create(company=company, code="A", name="Branch A")


@pytest.fixture
def branch_b(company):
    return Branch.objects.unscoped().create(company=company, code="B", name="Branch B")


@pytest.fixture
def wh_a(company, branch_a):
    return Warehouse.objects.unscoped().create(company=company, branch=branch_a, code="WA", name="Warehouse A")


@pytest.fixture
def wh_b(company, branch_b):
    return Warehouse.objects.unscoped().create(company=company, branch=branch_b, code="WB", name="Warehouse B")


@pytest.fixture
def admin_user(make_user, roles, grant, company):
    u = make_user("admin@example.com")
    grant(u, roles["admin"], company)
    return u


@pytest.fixture
def platform_admin(make_user):
    return make_user("platform@example.com", is_superuser=True)


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def api_as(db):
    def _as(user):
        c = APIClient()
        c.force_login(user)
        return c

    return _as
