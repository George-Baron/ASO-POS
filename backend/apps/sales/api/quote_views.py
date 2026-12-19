from __future__ import annotations

from django.db.models import OuterRef, Prefetch, Subquery
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.sales.models import Quotation, QuotationLine, SalesOrder, SalesOrderLine
from apps.sales.services import quotes as svc

from . import quote_serializers as s


def _scope(request, company_id, branch_id):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first()
    if company is None or branch is None:
        raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
    return company, branch


class QuotationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Write a quotation, edit it while it is a draft, send, accept or decline it, then turn it into an order."""

    model, serializer_class = Quotation, s.QuotationSerializer
    http_method_names = ["get", "post", "put", "head", "options"]
    permission_map = {"list": "sales.quote.view", "retrieve": "sales.quote.view", "create": "sales.quote.manage", "update": "sales.quote.manage",
                      "send": "sales.quote.manage", "accept": "sales.quote.manage", "decline": "sales.quote.manage",
                      "convert": "sales.order.manage"}

    def get_queryset(self):
        u = self.request.user
        lines = QuotationLine.objects.for_user(u).order_by("line_no")
        qs = Quotation.objects.for_user(u).prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")
        qs = qs.annotate(_order_id=Subquery(SalesOrder.objects.unscoped().filter(quotation_id=OuterRef("pk")).values("pk")[:1]))
        p = self.request.query_params
        if st := p.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, q, code=status.HTTP_200_OK):
        return Response(s.QuotationSerializer(self.get_queryset().get(pk=q.pk)).data, status=code)

    @extend_schema(request=s.QuotationCreateSerializer, responses={201: s.QuotationSerializer, 200: s.QuotationSerializer})
    def create(self, request, *args, **kwargs):
        body = s.QuotationCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        q, created = svc.create_quotation(actor=request.user, company=company, branch=branch, client_key=d["client_key"],
                                          customer_name=d["customer_name"], valid_until=d["valid_until"], lines=s.to_lines(d["lines"]),
                                          customer_id=d["customer_id"], customer_phone=d["customer_phone"], memo=d["memo"])
        return self._out(q, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=s.QuotationWriteSerializer, responses={200: s.QuotationSerializer})
    def update(self, request, *args, **kwargs):
        body = s.QuotationWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        q = svc.update_quotation(actor=request.user, quotation=self.get_object(), customer_name=d["customer_name"], valid_until=d["valid_until"],
                                 lines=s.to_lines(d["lines"]), customer_id=d["customer_id"], customer_phone=d["customer_phone"], memo=d["memo"])
        return self._out(q)

    @extend_schema(request=None, responses={200: s.QuotationSerializer})
    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        return self._out(svc.send_quotation(actor=request.user, quotation=self.get_object()))

    @extend_schema(request=None, responses={200: s.QuotationSerializer})
    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        return self._out(svc.accept_quotation(actor=request.user, quotation=self.get_object()))

    @extend_schema(request=s.QuoteReasonSerializer, responses={200: s.QuotationSerializer})
    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        body = s.QuoteReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._out(svc.decline_quotation(actor=request.user, quotation=self.get_object(), reason=body.validated_data["reason"]))

    @extend_schema(request=s.ConvertSerializer, responses={200: s.SalesOrderSerializer, 201: s.SalesOrderSerializer})
    @action(detail=True, methods=["post"])
    def convert(self, request, pk=None):
        body = s.ConvertSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        o, created = svc.convert_to_order(actor=request.user, quotation=self.get_object(), promised_date=body.validated_data["promised_date"])
        return Response(s.SalesOrderSerializer(_order_qs(request.user).get(pk=o.pk)).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


def _order_qs(user):
    lines = SalesOrderLine.objects.for_user(user).order_by("line_no")
    return SalesOrder.objects.for_user(user).select_related("quotation").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-created_at", "-pk")


class SalesOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Customer orders: taken directly or converted from a quotation, then fulfilled or cancelled."""

    model, serializer_class = SalesOrder, s.SalesOrderSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "sales.order.view", "retrieve": "sales.order.view", "create": "sales.order.manage",
                      "fulfil": "sales.order.manage", "cancel": "sales.order.manage"}

    def get_queryset(self):
        qs = _order_qs(self.request.user)
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, o, code=status.HTTP_200_OK):
        return Response(s.SalesOrderSerializer(self.get_queryset().get(pk=o.pk)).data, status=code)

    @extend_schema(request=s.SalesOrderCreateSerializer, responses={201: s.SalesOrderSerializer, 200: s.SalesOrderSerializer})
    def create(self, request, *args, **kwargs):
        body = s.SalesOrderCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        o, created = svc.create_order(actor=request.user, company=company, branch=branch, client_key=d["client_key"],
                                      customer_name=d["customer_name"], lines=s.to_lines(d["lines"]), order_date=d["order_date"],
                                      promised_date=d["promised_date"], customer_id=d["customer_id"], customer_phone=d["customer_phone"], memo=d["memo"],
                                      sales_rep=_rep_user(d["sales_rep"]))
        return self._out(o, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=s.NoteSerializer, responses={200: s.SalesOrderSerializer})
    @action(detail=True, methods=["post"])
    def fulfil(self, request, pk=None):
        body = s.NoteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._out(svc.fulfil_order(actor=request.user, order=self.get_object(), note=body.validated_data["note"]))

    @extend_schema(request=s.QuoteReasonSerializer, responses={200: s.SalesOrderSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = s.QuoteReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._out(svc.cancel_order(actor=request.user, order=self.get_object(), reason=body.validated_data["reason"]))


def _rep_user(user_id):
    if user_id is None:
        return None
    from apps.core.models import User
    u = User.objects.filter(pk=user_id).first()
    if u is None:
        raise ValidationFailure("Unknown sales rep.", code="not_a_rep")
    return u
