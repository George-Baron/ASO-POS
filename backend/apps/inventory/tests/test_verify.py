import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import AuditEvent
from apps.inventory.models import StockQuant
from apps.inventory.tasks import verify_stock_projection
from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db


def test_task_is_quiet_when_healthy_and_audits_drift(move, v1, loc_a1):
    receive(move, v1, loc_a1, 4, "10")
    assert verify_stock_projection() == 0
    assert not AuditEvent.objects.unscoped().filter(action="inventory.projection_drift").exists()
    StockQuant.objects.unscoped().update(quantity=5)
    assert verify_stock_projection() >= 1
    assert AuditEvent.objects.unscoped().filter(action="inventory.projection_drift").exists()


def test_command_exits_non_zero_on_drift(move, v1, loc_a1):
    receive(move, v1, loc_a1, 4, "10")
    out = io.StringIO()
    call_command("verify_stock_projection", stdout=out)
    assert "healthy" in out.getvalue()
    StockQuant.objects.unscoped().update(quantity=1)
    with pytest.raises(CommandError):
        call_command("verify_stock_projection", stdout=io.StringIO())


def test_the_check_is_scheduled_nightly():
    from django.conf import settings

    assert settings.CELERY_BEAT_SCHEDULE["verify-stock-projection"]["task"] == "apps.inventory.tasks.verify_stock_projection"
