"""Integration endpoints: key / webhook / log management (people), and the key-authenticated external API."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.lite import company_of
from apps.core.exceptions import PermissionFailure
from apps.integration.api import schema  # noqa: F401 - registers the OpenAPI scheme
from apps.integration.api.auth import ApiKeyAuthentication
from apps.integration.models import ApiKey, IntegrationLog, WebhookDelivery, WebhookEndpoint
from apps.integration.services import keys as ksvc
from apps.integration.services import webhooks as wsvc

CO = OpenApiParameter("company", int, required=True)


class KeyIn(serializers.Serializer):
    company = serializers.IntegerField()
    name = serializers.CharField(max_length=100)
    scopes = serializers.ListField(child=serializers.CharField(), allow_empty=False)
    rate_per_minute = serializers.IntegerField(required=False, default=60)


class HookIn(serializers.Serializer):
    company = serializers.IntegerField()
    url = serializers.URLField(max_length=500)
    event_types = serializers.ListField(child=serializers.CharField(), required=False, default=list)


class ActiveIn(serializers.Serializer):
    active = serializers.BooleanField()


def key_dict(k):
    return {"id": k.pk, "name": k.name, "prefix": k.prefix, "scopes": k.scopes, "rate_per_minute": k.rate_per_minute, "revoked_at": k.revoked_at.isoformat() if k.revoked_at else None,
            "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None, "created_at": k.created_at.isoformat()}


class KeysView(APIView):
    @extend_schema(operation_id="integration_keys_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company"), "integration.apikey.manage", any_branch=True)
        return Response({"results": [key_dict(k) for k in ApiKey.objects.unscoped().filter(company=c).order_by("-id")]})

    @extend_schema(operation_id="integration_keys_create", request=KeyIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        s = KeyIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        c = company_of(request, d["company"], "integration.apikey.manage", any_branch=True)
        k, raw = ksvc.create_key(actor=request.user, company=c, name=d["name"], scopes=d["scopes"], rate_per_minute=d["rate_per_minute"])
        return Response({**key_dict(k), "secret": raw, "note": "Copy this key now. It is not shown again."}, status=201)


class KeyRevokeView(APIView):
    @extend_schema(operation_id="integration_keys_revoke", request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        return Response(key_dict(ksvc.revoke_key(actor=request.user, key_id=pk)))


class WebhooksView(APIView):
    @extend_schema(operation_id="integration_webhooks_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company"), "integration.webhook.manage", any_branch=True)
        rows = WebhookEndpoint.objects.unscoped().filter(company=c).order_by("-id")
        return Response({"results": [{"id": e.pk, "url": e.url, "event_types": e.event_types, "active": e.active,
                                      "failed": e.deliveries.filter(status="failed").count(), "pending": e.deliveries.filter(status="pending").count()} for e in rows]})

    @extend_schema(operation_id="integration_webhooks_create", request=HookIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        s = HookIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        c = company_of(request, d["company"], "integration.webhook.manage", any_branch=True)
        e, secret = wsvc.create_endpoint(actor=request.user, company=c, url=d["url"], event_types=d["event_types"])
        return Response({"id": e.pk, "url": e.url, "secret": secret, "note": "Copy this signing secret now. It is not shown again."}, status=201)


class WebhookActiveView(APIView):
    @extend_schema(operation_id="integration_webhooks_active", request=ActiveIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        s = ActiveIn(data=request.data)
        s.is_valid(raise_exception=True)
        e = wsvc.set_active(actor=request.user, endpoint_id=pk, active=s.validated_data["active"])
        return Response({"id": e.pk, "active": e.active})


class DeliveriesView(APIView):
    @extend_schema(operation_id="integration_deliveries_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company"), "integration.webhook.manage", any_branch=True)
        rows = WebhookDelivery.objects.unscoped().filter(endpoint__company=c).order_by("-id")[:200]
        return Response({"results": [{"id": d.pk, "endpoint": d.endpoint_id, "event_id": d.event_id, "event_type": d.event_type, "status": d.status, "attempts": d.attempts,
                                      "next_attempt_at": d.next_attempt_at.isoformat(), "last_error": d.last_error} for d in rows]})


class DeliveryRetryView(APIView):
    @extend_schema(operation_id="integration_deliveries_retry", request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        d = wsvc.retry_now(actor=request.user, delivery_id=pk)
        return Response({"id": d.pk, "status": d.status})


class LogView(APIView):
    @extend_schema(operation_id="integration_log_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = company_of(request, request.query_params.get("company"), "integration.log.view", any_branch=True)
        rows = IntegrationLog.objects.unscoped().filter(company=c).order_by("-id")[:200]
        return Response({"results": [{"id": r.pk, "direction": r.direction, "request_id": r.request_id, "subject": r.subject, "action": r.action, "status_code": r.status_code,
                                      "detail": r.detail, "at": r.created_at.isoformat()} for r in rows]})


# ---- external API (API key) -------------------------------------------------
class ExtBase(APIView):
    authentication_classes = [ApiKeyAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes: list = []
    scope = ""

    def finalize_response(self, request, response, *a, **kw):
        response = super().finalize_response(request, response, *a, **kw)
        key = getattr(request, "auth", None)
        if isinstance(key, ApiKey):
            ksvc.log(company_id=key.company_id, direction="in", subject=key.prefix, action=f"{request.method} {request.path}", status_code=response.status_code)
        return response

    def key(self, request) -> ApiKey:
        k = request.auth
        if self.scope and not ksvc.key_allows(k, self.scope):
            raise PermissionFailure("This key is not allowed to do that.", code="scope_denied")
        return k


class ExtPingView(ExtBase):
    @extend_schema(operation_id="ext_ping", responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        k = self.key(request)
        return Response({"ok": True, "company": k.company_id, "key": k.prefix})


class ExtVariantsView(ExtBase):
    scope = "catalog.product.view"

    @extend_schema(operation_id="ext_variants", responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.catalog.models import Variant

        k = self.key(request)
        rows = Variant.objects.unscoped().filter(company_id=k.company_id, is_active=True).order_by("sku")[:1000]
        return Response({"results": [{"sku": v.sku, "name": v.name, "product": v.product.name} for v in rows.select_related("product")]})
