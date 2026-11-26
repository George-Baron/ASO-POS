"""The two scheduled jobs (outbox dispatch every 10 s, stock check at 02:30) for hosting with no Celery worker."""

import logging
import threading
import time
from datetime import datetime

logger = logging.getLogger(__name__)


def _loop() -> None:
    from apps.core.tasks import dispatch_outbox
    from apps.inventory.tasks import verify_stock_projection

    last_check_day = None
    while True:
        try:
            dispatch_outbox()
            now = datetime.now()
            if now.hour == 2 and now.minute >= 30 and last_check_day != now.date():
                last_check_day = now.date()
                verify_stock_projection()
        except Exception:  # noqa: BLE001 - a failed run must never stop the loop
            logger.exception("in-process scheduled job failed")
        time.sleep(10)


def start() -> None:
    threading.Thread(target=_loop, name="aso-scheduler", daemon=True).start()
