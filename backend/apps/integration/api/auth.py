from __future__ import annotations

from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, Throttled

from apps.integration.services import keys


class ApiKeyAuthentication(BaseAuthentication):
    """Authorization: Api-Key <prefix>.<secret>. Checked against the database on every request, so a revoked key stops at once."""
    keyword = b"api-key"

    def authenticate_header(self, request):
        return "Api-Key"

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword:
            return None
        if len(parts) != 2:
            raise AuthenticationFailed("Malformed API key header.")
        key = keys.authenticate(parts[1].decode(errors="ignore"))
        if key is None:
            raise AuthenticationFailed("That API key is not valid or has been revoked.")
        try:
            keys.enforce_rate(key)
        except keys.RateLimited:
            keys.log(company_id=key.company_id, direction="in", subject=key.prefix, action=request.path, status_code=429, detail="rate limit")
            raise Throttled(detail="Too many requests for this key.") from None
        from django.utils import timezone
        type(key).objects.unscoped().filter(pk=key.pk).update(last_used_at=timezone.now())
        return key.created_by, key
