from celery import shared_task

from . import events


@shared_task(name="apps.core.tasks.dispatch_outbox")
def dispatch_outbox() -> int:
    return events.dispatch_pending()
