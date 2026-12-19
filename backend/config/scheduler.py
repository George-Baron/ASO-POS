"""The scheduled jobs for hosting with no Celery worker: outbox dispatch and webhook delivery every 10 s; stock check at 02:30;
scheduled reports and approval escalation once a day from 03:00."""

import logging
import threading
import time
from datetime import datetime

logger = logging.getLogger(__name__)


def _loop() -> None:
    from apps.core.tasks import dispatch_outbox
    from apps.inventory.tasks import verify_stock_projection

    last_check_day = None
    last_daily = None
    while True:
        try:
            dispatch_outbox()
            _deliver_webhooks()
            now = datetime.now()
            if now.hour >= 3 and last_daily != now.date():
                last_daily = now.date()
                _daily()
            if now.hour == 2 and now.minute >= 30 and last_check_day != now.date():
                last_check_day = now.date()
                verify_stock_projection()
        except Exception:  # noqa: BLE001 - a failed run must never stop the loop
            logger.exception("in-process scheduled job failed")
        time.sleep(10)


def _deliver_webhooks() -> None:
    from apps.integration.services.webhooks import deliver_due
    deliver_due()


def _daily() -> None:
    from django.core.management import call_command
    for name in ("run_scheduled_reports", "escalate_approvals"):
        try:
            call_command(name)
        except Exception:  # noqa: BLE001 - one failing job must not stop the others
            logger.exception("daily job %s failed", name)


def start() -> None:
    threading.Thread(target=_loop, name="aso-scheduler", daemon=True).start()
