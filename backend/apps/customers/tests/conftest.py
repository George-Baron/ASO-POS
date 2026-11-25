import pytest

from apps.core.models import Role
from apps.core.tests.conftest import *  # noqa: F401,F403


@pytest.fixture
def boss(make_user, roles, grant, company):
    return grant(make_user("cboss@x.com"), roles["admin"], company).user  # admin role holds "*"


@pytest.fixture
def clerk_role():
    return Role.objects.create(name="CustomerClerk", permissions=[
        "customers.customer.view", "customers.customer.create", "customers.customer.update", "customers.loyalty.post"])


@pytest.fixture
def clerk(make_user, grant, clerk_role, company, branch_a):
    """A branch-A-only user who holds the customer permissions."""
    return grant(make_user("clerk@x.com"), clerk_role, company, branch_a).user
