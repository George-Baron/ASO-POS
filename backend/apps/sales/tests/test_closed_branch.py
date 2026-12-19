import pytest

from apps.core.exceptions import PermissionFailure
from apps.core.services import admin_ops
from apps.sales.tests.conftest import *  # noqa: F401,F403
from apps.sales.tests.conftest import L, P

pytestmark = pytest.mark.django_db


def test_a_closed_branch_takes_no_sale_but_keeps_the_ones_it_made(boss, branch_a, till1, sell):
    sale, _ = sell(till1, [L_(till1)], [P("cash", "10")], txn="c-1")
    admin_ops.close_branch(actor=boss, branch=branch_a, reason="closing down")
    with pytest.raises(PermissionFailure) as e:
        sell(till1, [L_(till1)], [P("cash", "10")], txn="c-2")
    assert e.value.code == "branch_closed"
    from apps.sales.models import Sale
    assert Sale.objects.unscoped().filter(pk=sale.pk).exists()


def L_(till):
    from apps.catalog.models import Variant
    v = Variant.objects.unscoped().first()
    return L(v, "1", "10")
