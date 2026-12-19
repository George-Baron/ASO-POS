from __future__ import annotations

from datetime import date

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.models import (
    Account,
    BankStatement,
    BankStatementLine,
    FiscalPeriod,
    JournalEntry,
    JournalLine,
)
from apps.accounting.selectors import reports, statements
from apps.accounting.services import bank, chart, periods, posting, yearend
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
    permission_map = {"request_reopen": "accounting.period.manage", "list": "accounting.period.view", "retrieve": "accounting.period.view",
                      "create": "accounting.period.manage", "close": "accounting.period.manage",
                      "reopen": "accounting.period.reopen", "generate": "accounting.period.manage", "checks": "accounting.period.view"}

    def perform_create(self, serializer):
        d = serializer.validated_data
        serializer.instance = periods.create_period(actor=self.request.user, company=d["company"], name=d["name"],
                                                    start=d["start_date"], end=d["end_date"])

    @extend_schema(request=None, responses={200: s.FiscalPeriodSerializer})
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        return Response(s.FiscalPeriodSerializer(periods.close_period(actor=request.user, period=self.get_object())).data)

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["get"])
    def checks(self, request, pk=None):
        """What stops this period from closing (empty means it can close)."""
        return Response({"can_close": not (c := periods.close_checks(self.get_object())), "blockers": c})

    @extend_schema(request=s.ReasonSerializer, responses={200: s.FiscalPeriodSerializer})
    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        body = s.ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        p = periods.reopen_period(actor=request.user, period=self.get_object(), reason=body.validated_data["reason"])
        return Response(s.FiscalPeriodSerializer(p).data)

    @extend_schema(request=s.ReasonSerializer, responses={201: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["post"], url_path="request-reopen")
    def request_reopen(self, request, pk=None):
        body = s.ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        r = periods.request_reopen(actor=request.user, period=self.get_object(), reason=body.validated_data["reason"])
        return Response({"id": r.pk, "status": r.status}, status=status.HTTP_201_CREATED)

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


class BankStatementViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    """Enter a bank statement, match its lines to the books, book bank charges, and finish the reconciliation."""

    model, serializer_class = BankStatement, s.BankStatementSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "accounting.bank.view", "retrieve": "accounting.bank.view", "summary": "accounting.bank.view",
                      "candidates": "accounting.bank.view", "create": "accounting.bank.reconcile", "match": "accounting.bank.reconcile",
                      "unmatch": "accounting.bank.reconcile", "book": "accounting.bank.reconcile", "auto_match": "accounting.bank.reconcile",
                      "finish": "accounting.bank.reconcile"}

    def get_queryset(self):
        lines = BankStatementLine.objects.for_user(self.request.user).select_related("match").order_by("line_no")
        qs = BankStatement.objects.for_user(self.request.user).select_related("account").prefetch_related(Prefetch("lines", queryset=lines)).order_by("-period_end", "-pk")
        company = self.request.query_params.get("company")
        return qs.filter(company_id=company) if company and company.isdigit() else qs

    def _out(self, st, code=status.HTTP_200_OK):
        return Response(s.BankStatementSerializer(self.get_queryset().get(pk=st.pk)).data, status=code)

    def _line(self, st, line_id):
        ln = BankStatementLine.objects.for_user(self.request.user).filter(statement=st, pk=line_id).first()
        if ln is None:
            raise ValidationFailure("Unknown statement line.", code="unknown_line")
        return ln

    @extend_schema(request=s.BankStatementCreateSerializer, responses={201: s.BankStatementSerializer, 200: s.BankStatementSerializer})
    def create(self, request, *args, **kwargs):
        body = s.BankStatementCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = _company(request, d["company"])
        acct = Account.objects.for_user(request.user).filter(pk=d["account"], company=company).first()
        if acct is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        st, created = bank.import_statement(
            actor=request.user, company=company, account=acct, reference=d["reference"], period_start=d["period_start"], period_end=d["period_end"],
            opening_balance=d["opening_balance"], closing_balance=d["closing_balance"], client_key=d["client_key"],
            lines=[bank.StatementLineIn(x["txn_date"], x["amount"], x["description"], x["reference"]) for x in d["lines"]])
        return self._out(st, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["get"])
    def summary(self, request, pk=None):
        return Response(bank.summary(self.get_object()))

    @extend_schema(parameters=[OpenApiParameter("line", int, required=True), OpenApiParameter("days", int)], responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["get"])
    def candidates(self, request, pk=None):
        """Ledger lines on this account with exactly the line's amount, not yet matched."""
        ln_id = request.query_params.get("line", "")
        if not ln_id.isdigit():
            raise ValidationFailure("line is required.", code="line_required")
        days = request.query_params.get("days")
        ln = self._line(self.get_object(), int(ln_id))
        found = bank.candidates(ln, days=int(days) if days and days.isdigit() else None)
        return Response([{"journal_line": j.pk, "date": j.entry.entry_date, "reference": j.entry.reference,
                          "description": j.description or j.entry.memo, "amount": str(bank.signed(j))} for j in found])

    @extend_schema(request=s.BankMatchInSerializer, responses={200: s.BankStatementSerializer})
    @action(detail=True, methods=["post"])
    def match(self, request, pk=None):
        body = s.BankMatchInSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        st = self.get_object()
        bank.match(actor=request.user, line=self._line(st, body.validated_data["line"]), journal_line_id=body.validated_data["journal_line"])
        return self._out(st)

    @extend_schema(request=s.BankLineRefSerializer, responses={200: s.BankStatementSerializer})
    @action(detail=True, methods=["post"])
    def unmatch(self, request, pk=None):
        body = s.BankLineRefSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        st = self.get_object()
        bank.unmatch(actor=request.user, line=self._line(st, body.validated_data["line"]))
        return self._out(st)

    @extend_schema(request=s.BankBookSerializer, responses={200: s.BankStatementSerializer})
    @action(detail=True, methods=["post"])
    def book(self, request, pk=None):
        body = s.BankBookSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        st = self.get_object()
        acct = Account.objects.for_user(request.user).filter(pk=body.validated_data["account"], company_id=st.company_id).first()
        if acct is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        bank.book_line(actor=request.user, line=self._line(st, body.validated_data["line"]), counter_account=acct, memo=body.validated_data["memo"])
        return self._out(st)

    @extend_schema(request=s.BankAutoMatchSerializer, responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["post"], url_path="auto-match")
    def auto_match(self, request, pk=None):
        body = s.BankAutoMatchSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        st = self.get_object()
        n = bank.auto_match(actor=request.user, statement=st, days=body.validated_data["days"])
        return Response({"matched": n, "statement": s.BankStatementSerializer(self.get_queryset().get(pk=st.pk)).data})

    @extend_schema(request=None, responses={200: s.BankStatementSerializer})
    @action(detail=True, methods=["post"])
    def finish(self, request, pk=None):
        st = self.get_object()
        bank.finish(actor=request.user, statement=st)
        return self._out(st)


def _stmt_company(request) -> int:
    try:
        return int(request.query_params.get("company", ""))
    except ValueError:
        raise ValidationFailure("company is required.", code="company_required") from None


def _day(request, name, default=None) -> date:
    raw = request.query_params.get(name)
    if not raw:
        if default is None:
            raise ValidationFailure(f"{name} is required (YYYY-MM-DD).", code="bad_date")
        return default
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValidationFailure(f"{name} must be YYYY-MM-DD.", code="bad_date") from None


class _StatementView(APIView):
    def get_permissions(self):
        from rest_framework.permissions import IsAuthenticated

        from apps.core.api.permissions import MfaEnrolmentComplete

        return [IsAuthenticated(), MfaEnrolmentComplete()]


class IncomeStatementView(_StatementView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("start", OpenApiTypes.DATE, required=True),
                               OpenApiParameter("end", OpenApiTypes.DATE, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(statements.income_statement(request.user, _stmt_company(request), start=_day(request, "start"), end=_day(request, "end")))


class BalanceSheetView(_StatementView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True), OpenApiParameter("as_of", OpenApiTypes.DATE, required=True)],
                   responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(statements.balance_sheet(request.user, _stmt_company(request), as_of=_day(request, "as_of")))


class YearEndCloseView(APIView):
    @extend_schema(request=s.YearEndCloseSerializer, responses={201: s.JournalEntrySerializer})
    def post(self, request):
        body = s.YearEndCloseSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company = _company(request, d["company"])
        acct = Account.objects.for_user(request.user).filter(pk=d["retained_earnings"], company=company).first()
        if acct is None:
            raise ValidationFailure("Unknown account.", code="unknown_account")
        e = yearend.close_year(actor=request.user, company=company, start=d["start_date"], end=d["end_date"], retained_earnings=acct)
        lines = JournalLine.objects.for_user(request.user).select_related("account").order_by("line_no")
        e = JournalEntry.objects.for_user(request.user).prefetch_related(Prefetch("lines", queryset=lines)).select_related("reversal").get(pk=e.pk)
        return Response(s.JournalEntrySerializer(e).data, status=status.HTTP_201_CREATED)
