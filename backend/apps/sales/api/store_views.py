from __future__ import annotations

import hmac
import json

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import NotFound, ValidationFailure
from apps.core.models import Company, User
from apps.core.services import rbac
from apps.sales.models import StoreSettings, Terminal, WebOrder, WebOrderLine
from apps.sales.services import paystack
from apps.sales.services import web as svc

LABELS = {"pending_payment": "Waiting for payment", "paid": "Paid. We are preparing your order", "dispatched": "On its way", "delivered": "Delivered",
          "cancelled": "Cancelled"}


class _Public(APIView):
    """The shop's public pages: no login, no cookies (so no CSRF), rate limited."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_scope = "store"


class StoreProductsView(_Public):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, company_code):
        return Response(svc.catalogue(company_code))


class CartLineSerializer(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.CharField(max_length=20)


class CheckoutSerializer(serializers.Serializer):
    client_key = serializers.CharField(max_length=64)
    name = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=40)
    email = serializers.CharField(max_length=254)
    address = serializers.CharField(max_length=500)
    zone = serializers.IntegerField(required=False, allow_null=True, default=None)
    lines = CartLineSerializer(many=True)


class StoreCheckoutView(_Public):
    throttle_scope = "store_pay"

    @extend_schema(request=CheckoutSerializer, responses={201: OpenApiTypes.OBJECT, 200: OpenApiTypes.OBJECT})
    def post(self, request, company_code):
        body = CheckoutSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        order, url, created = svc.checkout(company_code=company_code, client_key=d["client_key"], name=d["name"], phone=d["phone"], email=d["email"],
                                           address=d["address"], lines=[svc.CartLine(x["variant"], x["quantity"]) for x in d["lines"]], zone_id=d["zone"])
        return Response({"order": order.paystack_reference, "token": order.public_token, "payment_url": url, "total": str(order.total)},
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class StoreOrderView(_Public):
    """The customer's order page. It needs the secret token from the link, and it re-checks payment with Paystack."""

    @extend_schema(parameters=[OpenApiParameter("token", str, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, company_code, ref):
        token = request.query_params.get("token", "")
        o = WebOrder.objects.unscoped().select_related("company").filter(company__code__iexact=company_code, paystack_reference=ref).first()
        if o is None or not hmac.compare_digest(o.public_token, token):
            raise NotFound("We could not find that order.")
        o = svc.verify_and_confirm(o)
        lines = WebOrderLine.objects.unscoped().filter(order=o).order_by("line_no")
        return Response({"reference": o.reference, "status": o.status, "status_label": LABELS.get(o.status, o.status), "total": str(o.total),
                         "delivery_fee": str(o.delivery_fee), "currency": o.company.base_currency, "paid": o.status in ("paid", "dispatched", "delivered"),
                         "lines": [{"name": ln.name, "quantity": str(ln.quantity), "unit_price": str(ln.unit_price), "amount": str(ln.line_subtotal + ln.line_tax)} for ln in lines]})


class PaystackWebhookView(_Public):
    """Paystack calls this when a payment completes. Only a message with a valid signature is believed."""

    @extend_schema(request=OpenApiTypes.OBJECT, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        raw = request.body
        if not paystack.signature_ok(raw, request.headers.get("X-Paystack-Signature", "")):
            return Response({"detail": "bad signature"}, status=status.HTTP_401_UNAUTHORIZED)
        try:
            msg = json.loads(raw.decode())
            event, data = str(msg.get("event", "")), msg.get("data") or {}
            ref, st, amount, cur = str(data.get("reference", "")), str(data.get("status", "")), int(data.get("amount") or 0), str(data.get("currency", ""))
        except (ValueError, TypeError, AttributeError):
            return Response({"detail": "unreadable"}, status=status.HTTP_400_BAD_REQUEST)
        if event != "charge.success":
            return Response({"ok": True, "result": "ignored"})
        return Response({"ok": True, "result": svc.confirm_payment(reference=ref, status=st, amount_kobo=amount, currency=cur, event=event)})


# ---- staff -----------------------------------------------------------------------------------------------------------

class WebOrderLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = WebOrderLine
        fields = ["line_no", "sku", "name", "quantity", "unit_price", "tax_rate", "line_subtotal", "line_tax"]
        read_only_fields = fields


class WebOrderSerializer(serializers.ModelSerializer):
    lines = WebOrderLineSerializer(many=True, read_only=True)
    receipt_no = serializers.SerializerMethodField()

    class Meta:
        model = WebOrder
        fields = ["id", "company", "branch", "reference", "status", "customer_name", "customer_phone", "customer_email", "delivery_address", "subtotal",
                  "tax_total", "total", "paid_at", "sale", "receipt_no", "posting_error", "payment_issue", "closing_note", "paystack_reference", "created_at", "lines"]
        read_only_fields = fields

    def get_receipt_no(self, obj) -> str:
        return obj.sale.receipt_no if obj.sale_id else ""


class WebOrderReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class WebOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Online shop orders: see what is paid, retry posting, dispatch, deliver, cancel an unpaid one."""

    model, serializer_class = WebOrder, WebOrderSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.web.view", "retrieve": "sales.web.view", "retry_posting": "sales.web.manage", "send_out": "sales.web.manage",
                      "deliver": "sales.web.manage", "cancel": "sales.web.manage"}

    def get_queryset(self):
        u = self.request.user
        lines = WebOrderLine.objects.for_user(u).order_by("line_no")
        qs = WebOrder.objects.for_user(u).select_related("sale").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, o):
        return Response(WebOrderSerializer(self.get_queryset().get(pk=o.pk)).data)

    @extend_schema(request=None, responses={200: WebOrderSerializer})
    @action(detail=True, methods=["post"], url_path="retry-posting")
    def retry_posting(self, request, pk=None):
        return self._out(svc.retry_posting(actor=request.user, order=self.get_object()))

    @extend_schema(request=None, responses={200: WebOrderSerializer})
    @action(detail=True, methods=["post"], url_path="dispatch")
    def send_out(self, request, pk=None):  # not "dispatch": that name belongs to the view machinery
        return self._out(svc.dispatch_order(actor=request.user, order=self.get_object()))

    @extend_schema(request=None, responses={200: WebOrderSerializer})
    @action(detail=True, methods=["post"])
    def deliver(self, request, pk=None):
        return self._out(svc.deliver_order(actor=request.user, order=self.get_object()))

    @extend_schema(request=WebOrderReasonSerializer, responses={200: WebOrderSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = WebOrderReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._out(svc.cancel_unpaid(actor=request.user, order=self.get_object(), reason=body.validated_data["reason"]))


class StoreSettingsBody(serializers.Serializer):
    company = serializers.IntegerField()
    enabled = serializers.BooleanField()
    terminal = serializers.IntegerField(required=False, allow_null=True, default=None)
    service_user = serializers.IntegerField(required=False, allow_null=True, default=None)
    delivery_income = serializers.IntegerField(required=False, allow_null=True, default=None)


class StoreSettingsView(APIView):
    """Switch the shop on and choose the terminal it sells from and the user its sales are posted under."""

    def _company(self, request, cid) -> Company:
        company = Company.objects.for_user(request.user).filter(pk=cid).first() if str(cid).isdigit() else None
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        rbac.require_perm(request.user, "sales.setup.manage", company.pk)
        return company

    def _out(self, company):
        st = StoreSettings.objects.unscoped().filter(company=company).first()
        return {"enabled": bool(st and st.enabled), "terminal": st.terminal_id if st else None, "service_user": st.service_user_id if st else None, "delivery_income": st.delivery_income_id if st else None,
                "paystack_configured": paystack.configured(), "shop_path": f"/shop/{company.code}",
                "terminals": [{"id": t.pk, "code": t.code, "name": t.name} for t in Terminal.objects.unscoped().filter(company=company, is_active=True).order_by("code")],
                "users": [{"id": u.pk, "name": u.full_name or u.email, "email": u.email}
                          for u in User.objects.filter(is_active=True, assignments__company=company).distinct().order_by("email")[:200]]}

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(self._out(self._company(request, request.query_params.get("company", ""))))

    @extend_schema(request=StoreSettingsBody, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = StoreSettingsBody(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = self._company(request, d["company"])
        svc.set_store(actor=request.user, company=company, enabled=d["enabled"], terminal_id=d["terminal"], service_user_id=d["service_user"], delivery_income_id=d.get("delivery_income"))
        return Response(self._out(company))
