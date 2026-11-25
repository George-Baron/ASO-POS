from __future__ import annotations

from django.utils import timezone

from apps.core.models import Notification


def notify(*, user, title: str, body: str = "", link: str = "", kind: str = "") -> Notification:
    return Notification.objects.create(user=user, title=title[:200], body=body[:500], link=link[:300], kind=kind)


def mark_read(*, user, notification_id: int) -> int:
    return Notification.objects.filter(user=user, pk=notification_id, read_at__isnull=True).update(
        read_at=timezone.now()
    )


def mark_all_read(*, user) -> int:
    return Notification.objects.filter(user=user, read_at__isnull=True).update(read_at=timezone.now())
