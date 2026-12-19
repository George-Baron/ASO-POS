import pytest

pytestmark = pytest.mark.django_db


def test_the_in_process_daily_and_webhook_jobs_run_on_an_empty_system():
    from config import scheduler
    scheduler._deliver_webhooks()
    scheduler._daily()
