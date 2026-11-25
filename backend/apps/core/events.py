"""Domain events (architecture §3.1 rule 4).

``emit`` runs in-process handlers synchronously inside the caller's transaction (for atomic side
effects) and writes an ``OutboxEvent`` row in the same transaction; Celery dispatches the outbox
later for handlers that may lag.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from django.db import transaction

logger = logging.getLogger(__name__)

_sync_handlers: dict[str, list[Callable[[dict[str, Any]], None]]] = defaultdict(list)
_async_handlers: dict[str, list[Callable[[dict[str, Any]], None]]] = defaultdict(list)

# Event names published by core
APPROVAL_REQUESTED = "core.approval_requested"
APPROVAL_APPROVED = "core.approval_approved"
APPROVAL_REJECTED = "core.approval_rejected"
APPROVAL_CANCELLED = "core.approval_cancelled"


def subscribe(name: str, handler: Callable[[dict[str, Any]], None], *, atomic: bool = True) -> None:
    (_sync_handlers if atomic else _async_handlers)[name].append(handler)


def emit(name: str, payload: dict[str, Any]) -> None:
    from apps.core.models import OutboxEvent

    OutboxEvent.objects.create(name=name, payload=payload)
    for handler in _sync_handlers.get(name, []):
        handler(payload)  # same transaction: an exception rolls the whole change back


def dispatch_pending(batch: int = 100) -> int:
    """Deliver undispatched outbox rows to async handlers. Returns the number dispatched."""
    from django.utils import timezone

    from apps.core.models import OutboxEvent

    done = 0
    with transaction.atomic():
        rows = list(OutboxEvent.objects.select_for_update(skip_locked=True).filter(dispatched_at__isnull=True)[:batch])
        for row in rows:
            row.attempts += 1
            try:
                for handler in _async_handlers.get(row.name, []):
                    handler(row.payload)
                row.dispatched_at = timezone.now()
                done += 1
            except Exception:  # noqa: BLE001 - keep the row for retry, never lose the event
                logger.exception("outbox handler failed for %s", row.name)
            row.save(update_fields=["attempts", "dispatched_at"])
    return done
