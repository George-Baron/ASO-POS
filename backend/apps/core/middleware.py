import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .context import RequestContext, reset_context, set_context

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _client_ip(request) -> str | None:
    """Client address, trusting only the last ``TRUSTED_PROXY_COUNT`` X-Forwarded-For hops (see settings)."""
    remote = request.META.get("REMOTE_ADDR") or None
    n = settings.TRUSTED_PROXY_COUNT
    fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if n <= 0 or not fwd:
        return remote
    hops = [h.strip() for h in fwd.split(",") if h.strip()]
    return hops[-n] if len(hops) >= n else remote


class RequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        rid = request.META.get("HTTP_X_REQUEST_ID", "")
        rid = rid if _SAFE_ID.match(rid) else uuid.uuid4().hex
        terminal = request.META.get("HTTP_X_TERMINAL_ID", "")
        terminal = terminal if _SAFE_ID.match(terminal) else ""
        token = set_context(
            RequestContext(
                request_id=rid,
                ip=_client_ip(request),
                terminal_id=terminal,
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:300],
            )
        )
        try:
            response = self.get_response(request)
        finally:
            reset_context(token)
        response["X-Request-ID"] = rid
        return response


class SessionTrackingMiddleware:
    """Keeps ``UserSession.last_seen_at`` fresh (at most once a minute per session)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        key = getattr(getattr(request, "session", None), "session_key", None)
        if user is not None and user.is_authenticated and key:
            from .models import UserSession

            now = timezone.now()
            UserSession.objects.filter(
                session_key=key, last_seen_at__lt=now - timedelta(seconds=60)
            ).update(last_seen_at=now)
        return response
