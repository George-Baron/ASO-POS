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
from apps.core.models import Branch, Company, StockLocation
from apps.core.services import rbac
from apps.purchasing.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchasingAccounts,
    Supplier,
    SupplierBill,
    SupplierBillLine,
    SupplierPayment,
)
from apps.purchasing.services import bills as bill_svc
from apps.purchasing.services import orders as order_svc
from apps.purchasing.services import receiving as receipt_svc
from apps.purchasing.services import setup as setup_svc
from apps.purchasing.services import suppliers as supplier_svc

from . import serializers as s


def _scope(request, company_id, branch_id=None):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    branch = None
    if branch_id is not None:
        branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first()
    if company is None or (branch_id is not None and branch is None):
        raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
    return company, branch


class SupplierViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = Supplier, s.SupplierSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {"list": "purchasing.supplier.view", "retrieve": "purchasing.supplier.view",
                      "create": "purchasing.supplier.manage", "partial_update": "purchasing.supplier.manage"}
    company_level_permissions = True

    def get_queryset(self):
        qs = Supplier.objects.for_user(self.request.user).order_by("code")
        if (q := self.request.query_params.get("q")):
            qs = qs.filter(name__icontains=q) | qs.filter(code__icontains=q)
        return qs

    @extend_schema(request=s.SupplierCreateSerializer, responses={201: s.SupplierSerializer})
    def create(self, request, *args, **kwargs):
        body = s.SupplierCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        sup = supplier_svc.create_supplier(actor=request.user, company=company, code=d["code"], name=d["name"], phone=d["phone"],
                                           email=d["email"], address=d["address"], payment_terms_days=d["payment_terms_days"])
        return Response(s.SupplierSerializer(sup).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=s.SupplierUpdateSerializer, responses={200: s.SupplierSerializer})
    def partial_update(self, request, *args, **kwargs):
        body = s.SupplierUpdateSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        sup = self.get_object()
        d = dict(body.validated_data)
        active = d.pop("is_active", None)
        if d:
            sup = supplier_svc.update_supplier(actor=request.user, supplier=sup, **d)
        if active is not None and active != sup.is_active:
            sup = supplier_svc.set_active(actor=request.user, supplier=sup, active=active)
        return Response(s.SupplierSerializer(sup).data)


class OrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Create a draft, submit it for approval, then receive against it. Approving happens in the core approvals API."""

    model, serializer_class = PurchaseOrder, s.OrderSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "purchasing.order.view", "retrieve": "purchasing.order.view", "create": "purchasing.order.create",
                      "submit": "purchasing.order.create", "cancel": "purchasing.order.create", "close": "purchasing.order.create"}

    def get_queryset(self):
        u = self.request.user
        lines = PurchaseOrderLine.objects.for_user(u).select_related("variant__product").order_by("line_no")
        qs = (PurchaseOrder.objects.for_user(u).select_related("supplier").prefetch_related(Prefetch("lines", queryset=lines))
              .order_by("-created_at", "-pk"))
        p = self.request.query_params
        if st := p.get("status"):
            qs = qs.filter(status=st)
        if sup := p.get("supplier"):
            qs = qs.filter(supplier_id=sup)
        return qs

    def _out(self, o, code=status.HTTP_200_OK):
        return Response(s.OrderSerializer(self.get_queryset().get(pk=o.pk)).data, status=code)

    @extend_schema(request=s.OrderCreateSerializer, responses={201: s.OrderSerializer})
    def create(self, request, *args, **kwargs):
        body = s.OrderCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        sup = Supplier.objects.for_user(request.user).filter(pk=d["supplier"], company_id=company.pk).first()
        if sup is None:
            raise ValidationFailure("Unknown supplier.", code="unknown_supplier")
        o = order_svc.create_order(actor=request.user, company=company, branch=branch, supplier=sup, order_date=d["order_date"],
                                   expected_date=d["expected_date"], memo=d["memo"],
                                   lines=[order_svc.OrderLineIn(x["variant"], x["quantity"], x["unit_cost"], x.get("packaging")) for x in d["lines"]])
        return self._out(o, status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: s.OrderSerializer})
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        o = self.get_object()
        order_svc.submit_order(actor=request.user, order=o)
        return self._out(o)

    @extend_schema(request=s.PurchasingReasonSerializer, responses={200: s.OrderSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = s.PurchasingReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        o = self.get_object()
        order_svc.cancel_order(actor=request.user, order=o, reason=body.validated_data["reason"])
        return self._out(o)

    @extend_schema(request=s.PurchasingReasonSerializer, responses={200: s.OrderSerializer})
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        body = s.PurchasingReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        o = self.get_object()
        order_svc.close_order(actor=request.user, order=o, reason=body.validated_data["reason"])
        return self._out(o)


class ReceiptViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = GoodsReceipt, s.ReceiptSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "purchasing.receipt.view", "retrieve": "purchasing.receipt.view",
                      "create": "purchasing.receipt.create", "reverse": "purchasing.receipt.reverse"}

    def get_queryset(self):
        u = self.request.user
        lines = GoodsReceiptLine.objects.for_user(u).select_related("variant", "batch").order_by("line_no")
        qs = (GoodsReceipt.objects.for_user(u).select_related("supplier", "purchase_order", "reversal")
              .prefetch_related(Prefetch("lines", queryset=lines)).order_by("-received_at", "-pk"))
        p = self.request.query_params
        if po := p.get("purchase_order"):
            qs = qs.filter(purchase_order_id=po)
        if sup := p.get("supplier"):
            qs = qs.filter(supplier_id=sup)
        return qs

    @extend_schema(request=s.ReceiptCreateSerializer, responses={201: s.ReceiptSerializer, 200: s.ReceiptSerializer})
    def create(self, request, *args, **kwargs):
        body = s.ReceiptCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        sup = Supplier.objects.for_user(request.user).filter(pk=d["supplier"], company_id=company.pk).first()
        loc = StockLocation.objects.for_user(request.user).filter(pk=d["location"], company_id=company.pk).first()
        po = None
        if d["purchase_order"] is not None:
            po = PurchaseOrder.objects.for_user(request.user).filter(pk=d["purchase_order"], company_id=company.pk).first()
            if po is None:
                raise ValidationFailure("Unknown purchase order.", code="unknown_order")
        if sup is None or loc is None:
            raise ValidationFailure("Unknown supplier or location.", code="unknown_scope")
        before = GoodsReceipt.objects.unscoped().filter(company_id=company.pk, client_key=d["client_key"].strip()).exists()
        gr = receipt_svc.receive_goods(
            actor=request.user, company=company, branch=branch, supplier=sup, purchase_order=po, location=loc, client_key=d["client_key"],
            received_at=d["received_at"], supplier_ref=d["supplier_ref"], memo=d["memo"],
            lines=[receipt_svc.ReceiptLineIn(x["variant"], x["quantity"], x["unit_cost"], x["batch_number"], x["expiry_on"], x.get("packaging")) for x in d["lines"]])
        return Response(s.ReceiptSerializer(self.get_queryset().get(pk=gr.pk)).data,
                        status=status.HTTP_200_OK if before else status.HTTP_201_CREATED)

    @extend_schema(request=s.PurchasingReasonSerializer, responses={200: s.ReceiptSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = s.PurchasingReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        gr = self.get_object()
        receipt_svc.reverse_receipt(actor=request.user, receipt=gr, reason=body.validated_data["reason"])
        return Response(s.ReceiptSerializer(self.get_queryset().get(pk=gr.pk)).data)


class PurchasingAccountsView(APIView):
    throttle_scope = "sensitive"

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        company_id = int(request.query_params.get("company", 0) or 0)
        rbac.require_company_perm(request.user, "purchasing.setup.manage", company_id)
        row = PurchasingAccounts.objects.unscoped().filter(company_id=company_id).first()
        return Response({"company": company_id, "inventory": row.inventory_id if row else None, "grni": row.grni_id if row else None,
                         "payable": row.payable_id if row else None, "price_variance": row.price_variance_id if row else None})

    @extend_schema(request=s.AccountsSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.AccountsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        inv = Account.objects.unscoped().filter(pk=d["inventory"], company=company).first()
        grni = Account.objects.unscoped().filter(pk=d["grni"], company=company).first()
        if inv is None or grni is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        extra = {}
        for field in ("payable", "price_variance"):
            if d[field] is not None:
                extra[field] = Account.objects.unscoped().filter(pk=d[field], company=company).first()
                if extra[field] is None:
                    raise ValidationFailure("Unknown account.", code="unknown_account")
        row = setup_svc.set_purchasing_accounts(actor=request.user, company=company, inventory=inv, grni=grni, **extra)
        return Response({"company": company.pk, "inventory": row.inventory_id, "grni": row.grni_id, "payable": row.payable_id,
                         "price_variance": row.price_variance_id})


class BillViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = SupplierBill, s.BillSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "purchasing.bill.view", "retrieve": "purchasing.bill.view", "create": "purchasing.bill.create",
                      "reverse": "purchasing.bill.reverse", "aging": "purchasing.bill.view"}

    def get_queryset(self):
        u = self.request.user
        lines = SupplierBillLine.objects.for_user(u).select_related("variant", "receipt_line__receipt").order_by("line_no")
        qs = (SupplierBill.objects.for_user(u).select_related("supplier", "reversal")
              .prefetch_related(Prefetch("lines", queryset=lines)).order_by("-invoice_date", "-pk"))
        if sup := self.request.query_params.get("supplier"):
            qs = qs.filter(supplier_id=sup)
        return qs

    @extend_schema(request=s.BillCreateSerializer, responses={201: s.BillSerializer, 200: s.BillSerializer})
    def create(self, request, *args, **kwargs):
        body = s.BillCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        sup = Supplier.objects.for_user(request.user).filter(pk=d["supplier"], company_id=company.pk).first()
        if sup is None:
            raise ValidationFailure("Unknown supplier.", code="unknown_scope")
        before = SupplierBill.objects.unscoped().filter(company_id=company.pk, client_key=d["client_key"].strip()).exists()
        b = bill_svc.create_bill(actor=request.user, company=company, branch=branch, supplier=sup, supplier_invoice_no=d["supplier_invoice_no"],
                                 invoice_date=d["invoice_date"], client_key=d["client_key"], memo=d["memo"],
                                 lines=[bill_svc.BillLineIn(x["receipt_line"], x["quantity"], x["unit_cost"]) for x in d["lines"]])
        return Response(s.BillSerializer(self.get_queryset().get(pk=b.pk)).data, status=status.HTTP_200_OK if before else status.HTTP_201_CREATED)

    @extend_schema(request=s.PurchasingReasonSerializer, responses={200: s.BillSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = s.PurchasingReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        b = self.get_object()
        bill_svc.reverse_bill(actor=request.user, bill=b, reason=body.validated_data["reason"])
        return Response(s.BillSerializer(self.get_queryset().get(pk=b.pk)).data)

    @extend_schema(parameters=[OpenApiParameter("as_of", OpenApiTypes.DATE)], responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["get"])
    def aging(self, request):
        """What we owe, by how late it is. Buckets: not yet due, 1-30, 31-60, 61-90 and over 90 days past due."""
        from datetime import date as _date
        as_of = _date.fromisoformat(request.query_params.get("as_of") or _date.today().isoformat())
        buckets = {"current": 0, "1_30": 0, "31_60": 0, "61_90": 0, "over_90": 0}
        rows = []
        from decimal import Decimal
        for b in self.get_queryset().filter(reversal__isnull=True):
            owing = b.total - bill_svc.paid_amount(b.pk)
            if owing <= 0:
                continue
            late = (as_of - b.due_date).days
            key = "current" if late <= 0 else "1_30" if late <= 30 else "31_60" if late <= 60 else "61_90" if late <= 90 else "over_90"
            buckets[key] = Decimal(buckets[key]) + owing
            rows.append({"bill": b.pk, "reference": b.reference, "supplier": b.supplier_id, "supplier_name": b.supplier.name,
                         "due_date": b.due_date, "days_late": max(late, 0), "outstanding": str(owing)})
        return Response({"as_of": as_of, "buckets": {k: str(Decimal(v)) for k, v in buckets.items()}, "total": str(sum((Decimal(v) for v in buckets.values()), Decimal(0))), "bills": rows})


class PaymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = SupplierPayment, s.PaymentSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "purchasing.bill.view", "retrieve": "purchasing.bill.view", "create": "purchasing.payment.create",
                      "reverse": "purchasing.payment.reverse"}

    def get_queryset(self):
        qs = SupplierPayment.objects.for_user(self.request.user).select_related("bill__supplier", "reversal").order_by("-paid_at", "-pk")
        if b := self.request.query_params.get("bill"):
            qs = qs.filter(bill_id=b)
        return qs

    @extend_schema(request=s.PaymentCreateSerializer, responses={201: s.PaymentSerializer, 200: s.PaymentSerializer})
    def create(self, request, *args, **kwargs):
        body = s.PaymentCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        bill = SupplierBill.objects.for_user(request.user).filter(pk=d["bill"]).first()
        if bill is None:
            raise ValidationFailure("Unknown bill.", code="unknown_bill")
        acct = Account.objects.unscoped().filter(pk=d["paid_from"], company_id=bill.company_id).first()
        if acct is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        before = SupplierPayment.objects.unscoped().filter(company_id=bill.company_id, client_key=d["client_key"].strip()).exists()
        p = bill_svc.pay_bill(actor=request.user, bill=bill, paid_from=acct, amount=d["amount"], paid_at=d["paid_at"], client_key=d["client_key"],
                              payment_ref=d["payment_ref"])
        return Response(s.PaymentSerializer(self.get_queryset().get(pk=p.pk)).data, status=status.HTTP_200_OK if before else status.HTTP_201_CREATED)

    @extend_schema(request=s.PurchasingReasonSerializer, responses={200: s.PaymentSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = s.PurchasingReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = self.get_object()
        bill_svc.reverse_payment(actor=request.user, payment=p, reason=body.validated_data["reason"])
        return Response(s.PaymentSerializer(self.get_queryset().get(pk=p.pk)).data)
