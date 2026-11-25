"""Authentication for registered devices: ``Authorization: Device <token>``. Only the device endpoints opt in; the rest
of the API stays session-only, so a device token cannot reach it."""

from __future__ import annotations

from django.contrib.auth.models import AnonymousUser
from rest_framework import authentication, exceptions, permissions

from apps.sales.services.devices import DeviceCredential, authenticate_token


class DeviceTokenAuthentication(authentication.BaseAuthentication):
    keyword = "Device"

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).split()
        if not header or header[0].decode("latin-1").lower() != self.keyword.lower():
            return None
        if len(header) != 2:
            raise exceptions.AuthenticationFailed("Invalid device token header.")
        cred = authenticate_token(header[1].decode("latin-1"))
        if cred is None:
            raise exceptions.AuthenticationFailed("Invalid, expired or revoked device token.")
        return AnonymousUser(), cred

    def authenticate_header(self, request):
        return self.keyword


class IsRegisteredDevice(permissions.BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.auth, DeviceCredential)


class DisplaysAreReadOnly(permissions.BasePermission):
    """A customer-display token may only use safe methods."""

    message = "A display token is read-only."

    def has_permission(self, request, view):
        cred = request.auth
        return not (isinstance(cred, DeviceCredential) and cred.is_display and request.method not in permissions.SAFE_METHODS)


try:  # documents the device scheme in the OpenAPI schema
    from drf_spectacular.extensions import OpenApiAuthenticationExtension

    class DeviceTokenScheme(OpenApiAuthenticationExtension):
        target_class = "apps.sales.api.device_auth.DeviceTokenAuthentication"
        name = "deviceToken"

        def get_security_definition(self, auto_schema):
            return {"type": "apiKey", "in": "header", "name": "Authorization",
                    "description": "Registered device token, sent as `Device <token>`."}
except ImportError:  # pragma: no cover
    pass
