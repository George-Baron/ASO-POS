from __future__ import annotations

from django.db.models import Prefetch
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import PermissionFailure, ValidationFailure
from apps.core.models import Company
from apps.core.services import rbac
from apps.sales.api.device_auth import DeviceTokenAuthentication, DisplaysAreReadOnly, IsRegisteredDevice
from apps.sales.models import (
    Device,
    DeviceToken,
    RejectedSale,
    Sale,
    SaleLine,
    SalePayment,
    SaleReturn,
    SaleReturnLine,
    Shift,
    Terminal,
)
from apps.sales.selectors import sync as sync_sel
from apps.sales.services import cashiers as cashier_svc
from apps.sales.services import devices as device_svc
from apps.sales.services import rejections as rejection_svc
from apps.sales.services import returns as return_svc
from apps.sales.services import sales as svc
from apps.sales.services import setup
from apps.sales.services import sync as sync_svc

from . import serializers as s


class TerminalViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, ScopedViewSet):
    model, serializer_class = Terminal, s.TerminalSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.terminal.view", "retrieve": "sales.terminal.view", "create": "sales.terminal.manage"}

    def perform_create(self, serializer):
        d = serializer.validated_data
        serializer.instance = setup.create_terminal(actor=self.request.user, company=d["company"], branch=d["branch"],
                                                    stock_location=d["stock_location"], code=d["code"], name=d["name"])


class SaleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """``POST`` records a sale and is safe to retry: a replay returns the original with 200 instead of 201."""

    model, serializer_class = Sale, s.SaleSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.sale.view", "retrieve": "sales.sale.view", "create": "sales.sale.create"}

    def get_queryset(self):
        u = self.request.user
        qs = Sale.objects.for_user(u).order_by("-sold_at", "-pk").prefetch_related(
            Prefetch("lines", queryset=SaleLine.objects.for_user(u).select_related("variant")),
            Prefetch("payments", queryset=SalePayment.objects.for_user(u)))
        if t := self.request.query_params.get("terminal"):
            qs = qs.filter(terminal_id=t) if t.isdigit() else qs.none()
        if rc := self.request.query_params.get("receipt"):
            qs = qs.filter(receipt_no__iexact=rc.strip())
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["with_returnable"] = self.action == "retrieve" or "receipt" in self.request.query_params
        return ctx

    @extend_schema(request=s.SaleInSerializer, responses={201: s.SaleSerializer, 200: s.SaleSerializer})
    def create(self, request, *args, **kwargs):
        body = s.SaleInSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        terminal = Terminal.objects.for_user(request.user).filter(pk=d["terminal"]).first()
        if terminal is None:
            raise ValidationFailure("Unknown terminal.", code="unknown_terminal")
        sale, created = svc.record_sale(
            actor=request.user, terminal=terminal, client_txn_id=d["client_txn_id"], sold_at=d["sold_at"],
            lines=[svc.SaleLineIn(x["variant"], x["quantity"], x["unit_price"], x["tax_rate"], x["discount_percent"],
                                          x.get("packaging"), x.get("factor")) for x in d["lines"]],
            payments=[svc.PaymentIn(x["method"], x["amount"], x["reference"]) for x in d["payments"]])
        out = self.get_queryset().get(pk=sale.pk)
        return Response(s.SaleSerializer(out).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class ShiftViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Read-only for staff. Shifts are opened and closed by the till itself (``devices/sync/shifts/``)."""

    model, serializer_class = Shift, s.ShiftSerializer
    permission_map = {"list": "sales.shift.view", "retrieve": "sales.shift.view"}

    def get_queryset(self):
        qs = Shift.objects.for_user(self.request.user).select_related("terminal", "cashier").order_by("-opened_at", "-pk")
        p = self.request.query_params
        if (t := p.get("terminal")) is not None:
            qs = qs.filter(terminal_id=t) if t.isdigit() else qs.none()
        if p.get("status") == "open":
            qs = qs.filter(closed_at__isnull=True)
        elif p.get("status") == "closed":
            qs = qs.filter(closed_at__isnull=False)
        return qs


class RejectedSaleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Sales a till sent that the server refused. A manager reads why and dismisses with a reason; accepting happens on the till."""

    model, serializer_class = RejectedSale, s.RejectedSaleSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.rejected.view", "retrieve": "sales.rejected.view", "dismiss": "sales.rejected.resolve"}

    def get_queryset(self):
        qs = RejectedSale.objects.for_user(self.request.user).select_related("terminal").order_by("-last_rejected_at", "-pk")
        p = self.request.query_params
        if st := p.get("status"):
            qs = qs.filter(status=st)
        if t := p.get("terminal"):
            qs = qs.filter(terminal_id=t) if t.isdigit() else qs.none()
        return qs

    @extend_schema(request=s.SalesReasonSerializer, responses={200: s.RejectedSaleSerializer})
    @action(detail=True, methods=["post"])
    def dismiss(self, request, pk=None):
        body = s.SalesReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        row = self.get_object()
        rejection_svc.dismiss(actor=request.user, row=row, reason=body.validated_data["reason"])
        return Response(s.RejectedSaleSerializer(self.get_queryset().get(pk=row.pk)).data)


class ReturnViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Raise a return against a sale, submit it for approval, and pay it out once approved. Approving is in the core approvals API."""

    model, serializer_class = SaleReturn, s.ReturnSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.refund.view", "retrieve": "sales.refund.view", "create": "sales.refund.create",
                      "submit": "sales.refund.create", "cancel": "sales.refund.create", "complete": "sales.refund.complete"}

    def get_queryset(self):
        lines = SaleReturnLine.objects.select_related("sale_line__variant__product").order_by("sale_line__line_no")
        qs = (SaleReturn.objects.for_user(self.request.user).select_related("sale").prefetch_related(Prefetch("lines", queryset=lines))
              .order_by("-created_at", "-pk"))
        p = self.request.query_params
        if st := p.get("status"):
            qs = qs.filter(status=st)
        if sale := p.get("sale"):
            qs = qs.filter(sale_id=sale) if sale.isdigit() else qs.none()
        return qs

    def _out(self, r, code=status.HTTP_200_OK):
        return Response(s.ReturnSerializer(self.get_queryset().get(pk=r.pk)).data, status=code)

    @extend_schema(request=s.ReturnCreateSerializer, responses={201: s.ReturnSerializer, 200: s.ReturnSerializer})
    def create(self, request, *args, **kwargs):
        body = s.ReturnCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        sale = Sale.objects.for_user(request.user).filter(pk=d["sale"]).first()
        if sale is None:
            raise ValidationFailure("Unknown sale.", code="unknown_sale")
        ret, created = return_svc.create_return(
            actor=request.user, sale=sale, client_key=d["client_key"], reason=d["reason"], refund_method=d["refund_method"],
            lines=[return_svc.ReturnLineIn(x["sale_line"], x["quantity"]) for x in d["lines"]])
        return self._out(ret, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=None, responses={200: s.ReturnSerializer})
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        r = self.get_object()
        return_svc.submit_return(actor=request.user, ret=r)
        return self._out(r)

    @extend_schema(request=s.SalesReasonSerializer, responses={200: s.ReturnSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = s.SalesReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        r = self.get_object()
        return_svc.cancel_return(actor=request.user, ret=r, reason=body.validated_data["reason"])
        return self._out(r)

    @extend_schema(request=None, responses={200: s.ReturnSerializer})
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        r = self.get_object()
        return_svc.complete_return(actor=request.user, ret=r)
        return self._out(r)


class DeviceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Register tills and displays. The token appears in the create and rotate responses only, never again."""

    model, serializer_class = Device, s.DeviceSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.device.view", "retrieve": "sales.device.view", "create": "sales.device.manage",
                      "revoke": "sales.device.manage", "rotate_token": "sales.device.manage"}

    def get_queryset(self):
        u = self.request.user
        live = DeviceToken.objects.for_user(u).filter(revoked_at__isnull=True)
        qs = Device.objects.for_user(u).select_related("terminal").prefetch_related(Prefetch("tokens", queryset=live))
        if k := self.request.query_params.get("kind"):
            qs = qs.filter(kind=k)
        return qs.order_by("terminal__code", "kind", "pk")

    def _out(self, device, extra=None, code=status.HTTP_200_OK):
        data = s.DeviceSerializer(self.get_queryset().get(pk=device.pk)).data
        return Response({**data, **(extra or {})}, status=code)

    @extend_schema(request=s.DeviceRegisterSerializer, responses={201: OpenApiTypes.OBJECT})
    def create(self, request, *args, **kwargs):
        body = s.DeviceRegisterSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        terminal = Terminal.objects.for_user(request.user).filter(pk=d["terminal"]).first()
        if terminal is None:
            raise ValidationFailure("Unknown terminal.", code="unknown_terminal")
        device, token = device_svc.register_device(actor=request.user, terminal=terminal, kind=d["kind"], name=d["name"],
                                                   serial=d["serial"], expires_at=d["expires_at"])
        return self._out(device, {"token": token}, status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["post"], url_path="rotate-token")
    def rotate_token(self, request, pk=None):
        device = self.get_object()
        token = device_svc.rotate_token(actor=request.user, device=device)
        return self._out(device, {"token": token})

    @extend_schema(request=s.DeviceReasonSerializer, responses={200: s.DeviceSerializer})
    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        body = s.DeviceReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        device = self.get_object()
        device_svc.revoke_device(actor=request.user, device=device, reason=body.validated_data["reason"])
        return self._out(device)


class DeviceSelfView(APIView):
    """What a registered device sees about itself. Displays may only read; a till may report its app version."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(responses={200: s.DeviceSelfSerializer})
    def get(self, request):
        return Response(s.DeviceSelfSerializer(request.auth.device).data)

    @extend_schema(request=s.DeviceSelfSerializer, responses={200: s.DeviceSelfSerializer})
    def patch(self, request):
        body = s.DeviceSelfSerializer(request.auth.device, data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        device = device_svc.report_app_version(request.auth, body.validated_data.get("app_version", ""))
        return Response(s.DeviceSelfSerializer(device).data)


class DeviceSyncSalesView(APIView):
    """A till uploads its offline sale queue. Always recorded against the device's own terminal."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(request=s.SyncSalesBatchSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        body = s.SyncSalesBatchSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return Response({"results": sync_svc.upload_sales(request.auth, body.validated_data["sales"])})


class DeviceSyncShiftsView(APIView):
    """A till reports shift opens and closes, in order. Each event stands alone and is safe to replay."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(request=s.SyncShiftsBatchSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        body = s.SyncShiftsBatchSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return Response({"results": sync_svc.upload_shifts(request.auth, body.validated_data["events"])})


class DeviceSyncTillEventsView(APIView):
    """A till reports held sales, recalls, lines removed before payment and receipt reprints. Each is safe to replay."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(request=s.SyncTillEventsBatchSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        body = s.SyncTillEventsBatchSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return Response({"results": sync_svc.upload_till_events(request.auth, body.validated_data["events"])})


class VoidReportView(APIView):
    """Per cashier: lines removed before payment and whole sales voided, between two dates."""

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True), OpenApiParameter("from", OpenApiTypes.DATE, required=True),
                               OpenApiParameter("to", OpenApiTypes.DATE, required=True), OpenApiParameter("branch", int)],
                   responses={200: s.VoidReportRowSerializer(many=True)})
    def get(self, request):
        from datetime import date

        from apps.sales.services import till_events
        p = request.query_params
        company = Company.objects.for_user(request.user).filter(pk=p.get("company", "")).first() if p.get("company", "").isdigit() else None
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        branch_id = int(p["branch"]) if p.get("branch", "").isdigit() else None
        rbac.require_perm(request.user, "sales.sale.view", company.pk, branch_id)
        try:
            start, end = date.fromisoformat(p["from"]), date.fromisoformat(p["to"])
        except (KeyError, ValueError):
            raise ValidationFailure("Give from and to as dates (YYYY-MM-DD).", code="bad_dates") from None
        return Response(till_events.void_report(company_id=company.pk, start=start, end=end, branch_id=branch_id))


class TillRulesView(APIView):
    """The company's own till rules: the shift difference limit, what a loyalty point is worth, the offline redemption cap."""

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        company = Company.objects.for_user(request.user).filter(pk=request.query_params.get("company", "")).first() if request.query_params.get("company", "").isdigit() else None
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        rbac.require_perm(request.user, "sales.till_rules.manage", company.pk)
        return Response(setup.till_rules(company.pk))

    @extend_schema(request=s.TillRulesSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.TillRulesSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = dict(body.validated_data)
        company = Company.objects.for_user(request.user).filter(pk=d.pop("company")).first()
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        setup.set_till_rules(actor=request.user, company=company, **d)
        return Response(setup.till_rules(company.pk))


class DeviceSyncCustomersView(APIView):
    """Customers with a phone number, plus the loyalty earning rule, so the till can look a customer up with no connection."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.customers.services import (
            loyalty_rule,  # the one place sales reads customers; see pyproject ignore_imports
        )
        out = loyalty_rule.till_download(request.auth.device.company_id)
        rules = setup.till_rules(request.auth.device.company_id)  # what a point is worth and the offline cap: the company's own numbers
        out["rule"] = {**out["rule"], "value_per_point": rules["loyalty_value_per_point"], "offline_daily_cap": rules["loyalty_offline_daily_cap"]}
        return Response(out)


class DeviceSyncCatalogView(APIView):
    """Download the catalogue with barcodes and today's list price, in pages by cursor."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(parameters=[OpenApiParameter("after", OpenApiTypes.INT), OpenApiParameter("limit", OpenApiTypes.INT)],
                   responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        try:
            after, limit = int(request.query_params.get("after", 0)), int(request.query_params.get("limit", 200))
        except ValueError:
            raise ValidationFailure("after and limit must be numbers.", code="bad_request") from None
        d = request.auth.device
        rows, nxt = sync_sel.catalogue_page(company_id=d.company_id, branch_id=d.branch_id, after=after, limit=limit)
        return Response({"results": rows, "next_after": nxt})


def _company_and_user(company_id, user_id):
    from apps.core.models import Company, User

    company = Company.objects.unscoped().filter(pk=company_id).first()
    user = User.objects.filter(pk=user_id).first()
    if company is None or user is None:
        raise ValidationFailure("Unknown company or user.", code="not_found")
    return company, user


class CashierPinView(APIView):
    """Staff-side enrolment: who has a till PIN. The PIN and its hash are never returned."""

    throttle_scope = "sensitive"

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.core.services import rbac
        from apps.sales.models import CashierPin

        company_id = int(request.query_params.get("company", 0) or 0)
        rbac.require_company_perm(request.user, "sales.device.view", company_id)
        rows = CashierPin.objects.unscoped().filter(company_id=company_id).select_related("user").order_by("user_id")
        return Response([{"user": r.user_id, "name": r.user.full_name, "set_at": r.updated_at, "locked": bool(r.locked_until and r.locked_until > timezone.now())} for r in rows])


class CashierSetPinView(APIView):
    throttle_scope = "sensitive"

    @extend_schema(request=s.CashierPinSetSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        body = s.CashierPinSetSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        company, user = _company_and_user(body.validated_data["company"], body.validated_data["user"])
        cashier_svc.set_pin(actor=request.user, company=company, user=user, pin=body.validated_data["pin"])
        return Response({"user": user.pk, "enrolled": True})


class CashierRemovePinView(APIView):
    throttle_scope = "sensitive"

    @extend_schema(request=s.CashierRefSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        body = s.CashierRefSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        company, user = _company_and_user(body.validated_data["company"], body.validated_data["user"])
        cashier_svc.remove_pin(actor=request.user, company=company, user=user)
        return Response({"user": user.pk, "enrolled": False})


class DeviceSyncCashiersView(APIView):
    """The offline sign-in roster for this till's branch."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice]
    throttle_scope = "device"

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        if request.auth.is_display:
            raise PermissionFailure("A display has no cashier roster.", code="display_forbidden")
        return Response(cashier_svc.roster(request.auth))


class DeviceCashierLoginView(APIView):
    """Online PIN check with lockout. A wrong PIN, an unknown user and an unenrolled user all look the same."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(request=s.CashierLoginSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        from apps.core.models import User
        from apps.core.services import rbac

        body = s.CashierLoginSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = request.auth.device
        uid = body.validated_data["cashier"]
        ok = cashier_svc.verify_pin(d.company_id, uid, body.validated_data["pin"])
        user = User.objects.filter(pk=uid, is_active=True).first() if ok else None
        if not ok or user is None or not rbac.has_perm(user, "sales.sale.create", d.company_id, d.branch_id):
            raise ValidationFailure("Wrong PIN.", code="invalid_pin")
        return Response({"cashier": {"id": user.pk, "name": user.full_name}})


class DeviceVoidSaleView(APIView):
    """Void a sent sale from the till: needs a connection, a manager's PIN, and the shift to still be open."""

    authentication_classes = [DeviceTokenAuthentication]
    permission_classes = [IsRegisteredDevice, DisplaysAreReadOnly]
    throttle_scope = "device"

    @extend_schema(request=s.VoidSaleSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        from apps.core.models import User
        from apps.core.services import rbac
        from apps.sales.services import voids

        body = s.VoidSaleSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d, v = request.auth.device, body.validated_data
        cashier = User.objects.filter(pk=v["cashier"], is_active=True).first()
        if cashier is None or not rbac.has_perm(cashier, "sales.sale.create", d.company_id, d.branch_id):
            raise ValidationFailure("Unknown cashier.", code="invalid_cashier")
        voided, created = voids.void_sale(device_company_id=d.company_id, device_branch_id=d.branch_id, terminal_id=d.terminal_id,
                                          client_txn_id=v["client_txn_id"], cashier=cashier, manager_id=v["manager"], pin=v["pin"],
                                          reason=v["reason"], client_key=v["client_key"])
        return Response({"reference": voided.reference, "total": str(voided.total), "voided_at": voided.voided_at, "replayed": not created})


class PostingAccountsView(APIView):
    """Which ledger accounts a till sale posts to. Sales are refused until all six are set."""

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        cid = request.query_params.get("company", "")
        company = Company.objects.for_user(request.user).filter(pk=cid).first() if cid.isdigit() else None
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        rbac.require_perm(request.user, "sales.setup.manage", company.pk)
        return Response(setup.posting_accounts_view(company_id=company.pk))

    @extend_schema(request=s.PostingAccountsSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.PostingAccountsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = dict(body.validated_data)
        company = Company.objects.for_user(request.user).filter(pk=d.pop("company")).first()
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        setup.set_posting_accounts_by_id(actor=request.user, company=company, account_ids=d)
        return Response(setup.posting_accounts_view(company_id=company.pk))


class SalesSettingsView(APIView):
    """The company's till rules: the discount limit and the receipt header and footer. ``PUT`` changes only what it is given."""

    @staticmethod
    def _out(company_id):
        from apps.sales.models import SalesSettings
        row = SalesSettings.objects.unscoped().filter(company_id=company_id).first()
        return {"company": company_id, "max_discount_percent": str(svc.max_discount_percent(company_id)),
                "receipt_header": row.receipt_header if row else "", "receipt_footer": row.receipt_footer if row else "",
                "vat_enabled": svc.vat_rule(company_id)[0], "vat_rate": str(svc.vat_rule(company_id)[1])}

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: s.SalesSettingsSerializer})
    def get(self, request):
        cid = request.query_params.get("company", "")
        company = Company.objects.for_user(request.user).filter(pk=cid).first() if cid.isdigit() else None
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        rbac.require_perm(request.user, "sales.setup.manage", company.pk)
        return Response(self._out(company.pk))

    @extend_schema(request=s.SalesSettingsSerializer, responses={200: s.SalesSettingsSerializer})
    def put(self, request):
        body = s.SalesSettingsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = Company.objects.for_user(request.user).filter(pk=d["company"]).first()
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        now = self._out(company.pk)
        if "max_discount_percent" in d:
            setup.set_max_discount(actor=request.user, company=company, percent=d["max_discount_percent"])
        if "receipt_header" in d or "receipt_footer" in d:
            setup.set_receipt_text(actor=request.user, company=company, header=d.get("receipt_header", now["receipt_header"]),
                                   footer=d.get("receipt_footer", now["receipt_footer"]))
        if "vat_enabled" in d or "vat_rate" in d:
            setup.set_vat(actor=request.user, company=company, enabled=d.get("vat_enabled", now["vat_enabled"]), rate=d.get("vat_rate", now["vat_rate"]))
        return Response(self._out(company.pk))


class RecallTraceSalesView(APIView):
    """Which sales (and which customers) received units of the recalled batches."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk: int):
        from apps.inventory.models import Recall
        from apps.sales.services import recall_trace
        rc = Recall.objects.for_user(request.user).filter(pk=pk).first()
        if rc is None:
            raise ValidationFailure("Unknown recall.", code="not_found")
        return Response({"reference": rc.reference, **recall_trace.trace_sales(actor=request.user, recall=rc)})
