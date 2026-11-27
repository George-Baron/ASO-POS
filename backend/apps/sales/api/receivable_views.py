from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.models import Account
from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.services import rbac
from apps.sales.models import CustomerReceipt, PostingAccounts, SalesInvoice, SalesInvoiceLine, SalesOrder
from apps.sales.services import receivables as svc

from . import receivable_serializers as s


class InvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Raise an invoice from a customer order, reverse it, and see what customers owe by how late it is."""

    model, serializer_class = SalesInvoice, s.SalesInvoiceSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.invoice.view", "retrieve": "sales.invoice.view", "create": "sales.invoice.create",
                      "reverse": "sales.invoice.reverse", "aging": "sales.invoice.view"}

    def get_queryset(self):
        u = self.request.user
        lines = SalesInvoiceLine.objects.for_user(u).order_by("line_no")
        qs = (SalesInvoice.objects.for_user(u).select_related("order", "reversal").prefetch_related(Prefetch("lines", queryset=lines))
              .order_by("-invoice_date", "-pk"))
        if c := self.request.query_params.get("customer"):
            qs = qs.filter(customer_id=c) if c.isdigit() else qs.none()
        return qs

    @extend_schema(request=s.SalesInvoiceCreateSerializer, responses={201: s.SalesInvoiceSerializer, 200: s.SalesInvoiceSerializer})
    def create(self, request, *args, **kwargs):
        body = s.SalesInvoiceCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        order = SalesOrder.objects.for_user(request.user).filter(pk=d["order"]).first()
        if order is None:
            raise ValidationFailure("Unknown order.", code="unknown_order")
        inv, created = svc.create_invoice(actor=request.user, order=order, invoice_date=d["invoice_date"], terms_days=d["terms_days"],
                                          client_key=d["client_key"], memo=d["memo"])
        return Response(s.SalesInvoiceSerializer(self.get_queryset().get(pk=inv.pk)).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=s.ReceivablesReasonSerializer, responses={200: s.SalesInvoiceSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = s.ReceivablesReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        inv = self.get_object()
        svc.reverse_invoice(actor=request.user, invoice=inv, reason=body.validated_data["reason"])
        return Response(s.SalesInvoiceSerializer(self.get_queryset().get(pk=inv.pk)).data)

    @extend_schema(parameters=[OpenApiParameter("as_of", OpenApiTypes.DATE)], responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["get"])
    def aging(self, request):
        """What customers owe, by how late it is: not yet due, 1-30, 31-60, 61-90 and over 90 days past due."""
        try:
            as_of = date.fromisoformat(request.query_params.get("as_of") or date.today().isoformat())
        except ValueError:
            raise ValidationFailure("as_of must be a date (YYYY-MM-DD).", code="bad_date") from None
        buckets = {k: Decimal(0) for k in svc.BUCKETS}
        rows = []
        for i in self.get_queryset().filter(reversal__isnull=True):
            owing = i.total - svc.paid_amount(i.pk)
            if owing <= 0:
                continue
            late = (as_of - i.due_date).days
            buckets[svc.bucket_for(late)] += owing
            rows.append({"invoice": i.pk, "reference": i.reference, "customer_id": i.customer_id, "customer_name": i.customer_name,
                         "due_date": i.due_date, "days_late": max(late, 0), "outstanding": str(owing)})
        return Response({"as_of": as_of, "buckets": {k: str(v) for k, v in buckets.items()}, "total": str(sum(buckets.values(), Decimal(0))), "invoices": rows})


class ReceiptViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = CustomerReceipt, s.CustomerReceiptSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.invoice.view", "retrieve": "sales.invoice.view", "create": "sales.receipt.create", "reverse": "sales.receipt.reverse"}

    def get_queryset(self):
        qs = CustomerReceipt.objects.for_user(self.request.user).select_related("invoice", "reversal").order_by("-received_at", "-pk")
        if i := self.request.query_params.get("invoice"):
            qs = qs.filter(invoice_id=i) if i.isdigit() else qs.none()
        return qs

    @extend_schema(request=s.CustomerReceiptCreateSerializer, responses={201: s.CustomerReceiptSerializer, 200: s.CustomerReceiptSerializer})
    def create(self, request, *args, **kwargs):
        body = s.CustomerReceiptCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        inv = SalesInvoice.objects.for_user(request.user).filter(pk=d["invoice"]).first()
        if inv is None:
            raise ValidationFailure("Unknown invoice.", code="unknown_invoice")
        acct = Account.objects.unscoped().filter(pk=d["deposited_to"], company_id=inv.company_id).first()
        if acct is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        r, created = svc.receive_payment(actor=request.user, invoice=inv, deposited_to=acct, amount=d["amount"], received_at=d["received_at"],
                                         client_key=d["client_key"], payment_ref=d["payment_ref"])
        return Response(s.CustomerReceiptSerializer(self.get_queryset().get(pk=r.pk)).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=s.ReceivablesReasonSerializer, responses={200: s.CustomerReceiptSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = s.ReceivablesReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        r = self.get_object()
        svc.reverse_receipt(actor=request.user, receipt=r, reason=body.validated_data["reason"])
        return Response(s.CustomerReceiptSerializer(self.get_queryset().get(pk=r.pk)).data)


class ReceivableAccountView(APIView):
    """The account customer invoices post what customers owe to."""

    def _company(self, request, cid):
        company = Company.objects.for_user(request.user).filter(pk=cid).first() if str(cid).isdigit() else None
        if company is None:
            raise ValidationFailure("Unknown company.", code="unknown_company")
        rbac.require_perm(request.user, "sales.setup.manage", company.pk)
        return company

    def _out(self, company):
        row = PostingAccounts.objects.unscoped().select_related("receivable").filter(company=company).first()
        a = row.receivable if row else None
        options = Account.objects.unscoped().filter(company=company, type="asset", is_postable=True, is_active=True).order_by("code")[:500]
        return {"till_accounts_set": row is not None, "account": None if a is None else {"id": a.pk, "code": a.code, "name": a.name},
                "options": [{"id": o.pk, "code": o.code, "name": o.name} for o in options]}

    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(self._out(self._company(request, request.query_params.get("company", ""))))

    @extend_schema(request=s.ReceivableAccountSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.ReceivableAccountSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        company = self._company(request, body.validated_data["company"])
        acct = Account.objects.for_user(request.user).filter(pk=body.validated_data["account"], company=company).first()
        if acct is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        svc.set_receivable_account(actor=request.user, company=company, account=acct)
        return Response(self._out(company))
