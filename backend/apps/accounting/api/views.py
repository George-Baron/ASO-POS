from __future__ import annotations

from datetime import date

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.models import Account, FiscalPeriod, JournalEntry, JournalLine
from apps.accounting.selectors import reports
from apps.accounting.services import chart, periods, posting
from apps.core.api.permissions import ActionPermission
from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Company
from apps.core.services import rbac

from . import serializers as s


def _company(request, company_id) -> Company:
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    if company is None:
        raise ValidationFailure("Unknown company.", code="company_required")
    return company


class AccountViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                     mixins.UpdateModelMixin, ScopedViewSet):
    model, serializer_class = Account, s.AccountSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {"list": "accounting.account.view", "retrieve": "accounting.account.view",
                      "create": "accounting.account.manage", "partial_update": "accounting.account.manage",
                      "import_csv": "accounting.account.manage"}

    def perform_create(self, serializer):
        d = dict(serializer.validated_data)
        serializer.instance = chart.create_account(actor=self.request.user, company=d["company"], code=d["code"],
                                                   name=d["name"], type=d["type"], parent=d.get("parent"))

    def perform_update(self, serializer):
        d = dict(serializer.validated_data)
        d.pop("company", None)
        d.pop("parent", None)
        d.pop("code", None)
        serializer.instance = chart.update_account(actor=self.request.user, account=serializer.instance, **d)

    @extend_schema(request=s.ImportSerializer, responses={200: OpenApiTypes.OBJECT})
    @action(detail=False, methods=["post"], url_path="import")
    def import_csv(self, request):
        body = s.ImportSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        company = _company(request, body.validated_data["company"])
        return Response(chart.import_chart(actor=request.user, company=company, csv_text=body.validated_data["csv"]))


class FiscalPeriodViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, ScopedViewSet):
    model, serializer_class = FiscalPeriod, s.FiscalPeriodSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "accounting.period.view", "retrieve": "accounting.period.view",
                      "create": "accounting.period.manage", "close": "accounting.period.manage",
                      "reopen": "accounting.period.reopen", "generate": "accounting.period.manage"}

    def perform_create(self, serializer):
        d = serializer.validated_data
        serializer.instance = periods.create_period(actor=self.request.user, company=d["company"], name=d["name"],
                                                    start=d["start_date"], end=d["end_date"])

    @extend_schema(request=None, responses={200: s.FiscalPeriodSerializer})
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        return Response(s.FiscalPeriodSerializer(periods.close_period(actor=request.user, period=self.get_object())).data)

    @extend_schema(request=s.ReasonSerializer, responses={200: s.FiscalPeriodSerializer})
    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        body = s.ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = periods.reopen_period(actor=request.user, period=self.get_object(), reason=body.validated_data["reason"])
        return Response(s.FiscalPeriodSerializer(p).data)

    @extend_schema(request=s.FiscalYearSerializer, responses={201: s.FiscalPeriodSerializer(many=True)})
    @action(detail=False, methods=["post"])
    def generate(self, request):
        body = s.FiscalYearSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        company = _company(request, body.validated_data["company"])
        made = periods.generate_fiscal_year(actor=request.user, company=company, year=body.validated_data["year"])
        return Response(s.FiscalPeriodSerializer(made, many=True).data, status=status.HTTP_201_CREATED)


class JournalEntryViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Read-only. Entries are created by other modules through ``posting.post_entry``; corrected by reversal."""

    model, serializer_class = JournalEntry, s.JournalEntrySerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "accounting.journal.view", "retrieve": "accounting.journal.view",
                      "reverse": "accounting.journal.reverse"}

    def get_queryset(self):
        lines = JournalLine.objects.for_user(self.request.user).select_related("account").order_by("line_no")
        qs = super().get_queryset().prefetch_related(Prefetch("lines", queryset=lines)).select_related("reversal")
        company = self.request.query_params.get("company")
        return qs.filter(company_id=company) if company and company.isdigit() else qs

    @extend_schema(request=s.ReverseSerializer, responses={201: s.JournalEntrySerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = s.ReverseSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        rev = posting.reverse_entry(actor=request.user, entry=self.get_object(), reason=body.validated_data["reason"],
                                    entry_date=body.validated_data.get("entry_date"))
        rev = self.get_queryset().get(pk=rev.pk)
        return Response(s.JournalEntrySerializer(rev).data, status=status.HTTP_201_CREATED)


class TrialBalanceView(APIView):
    permission_classes = [ActionPermission]
    permission_map = {"get": "accounting.journal.view"}
    action = "get"

    def get_permissions(self):
        from rest_framework.permissions import IsAuthenticated

        from apps.core.api.permissions import MfaEnrolmentComplete

        return [IsAuthenticated(), MfaEnrolmentComplete(), ActionPermission()]

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True),
                               OpenApiParameter("as_of", OpenApiTypes.DATE)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        try:
            company_id = int(request.query_params.get("company", ""))
        except ValueError:
            raise ValidationFailure("company is required.", code="company_required") from None
        as_of = None
        if raw := request.query_params.get("as_of"):
            try:
                as_of = date.fromisoformat(raw)
            except ValueError:
                raise ValidationFailure("as_of must be YYYY-MM-DD.", code="bad_date") from None
        rbac.require_perm(request.user, "accounting.journal.view", company_id)
        return Response(reports.trial_balance(request.user, company_id, as_of=as_of))
