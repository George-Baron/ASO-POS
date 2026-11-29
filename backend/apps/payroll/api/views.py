"""Payroll API. Pay data is sensitive: every endpoint needs a payroll permission."""

from __future__ import annotations

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api.views import ScopedViewSet
from apps.core.exceptions import ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import rbac
from apps.payroll.models import (
    Employee,
    EmployeeComponentAmount,
    PayComponent,
    PayrollAccounts,
    PayrollRuleSet,
    PayRun,
    Payslip,
    PayslipLine,
    TaxBand,
)
from apps.payroll.services import employees as emp_svc
from apps.payroll.services import rules as rule_svc
from apps.payroll.services import runs as run_svc
from apps.payroll.services import setup as setup_svc

from . import serializers as s


def _scope(request, company_id, branch_id=None):
    company = Company.objects.for_user(request.user).filter(pk=company_id).first()
    branch = Branch.objects.for_user(request.user).filter(pk=branch_id, company_id=company_id).first() if branch_id is not None else None
    if company is None or (branch_id is not None and branch is None):
        raise ValidationFailure("Unknown company or branch.", code="unknown_scope")
    return company, branch


class PayrollAccountsView(APIView):
    throttle_scope = "sensitive"

    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        company_id = int(request.query_params.get("company", 0) or 0)
        rbac.require_company_perm(request.user, "payroll.setup.manage", company_id)
        row = PayrollAccounts.objects.unscoped().filter(company_id=company_id).first()
        return Response({"company": company_id, "net_pay_payable": row.net_pay_payable_id if row else None, "tax_payable": row.tax_payable_id if row else None})

    @extend_schema(request=s.PayrollAccountsSerializer, responses={200: OpenApiTypes.OBJECT})
    def put(self, request):
        body = s.PayrollAccountsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        row = setup_svc.set_accounts(actor=request.user, company=company, net_pay_payable_id=d["net_pay_payable"], tax_payable_id=d["tax_payable"])
        return Response({"company": company.pk, "net_pay_payable": row.net_pay_payable_id, "tax_payable": row.tax_payable_id})


class EmployeeViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = Employee, s.EmployeeSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {"list": "payroll.employee.view", "retrieve": "payroll.employee.view", "create": "payroll.employee.manage", "partial_update": "payroll.employee.manage"}

    def get_queryset(self):
        amounts = EmployeeComponentAmount.objects.for_user(self.request.user)
        qs = Employee.objects.for_user(self.request.user).prefetch_related(Prefetch("component_amounts", queryset=amounts)).order_by("code")
        if self.request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return qs

    def _out(self, e):
        return s.EmployeeSerializer(self.get_queryset().get(pk=e.pk)).data

    @extend_schema(request=s.EmployeeCreateSerializer, responses={201: s.EmployeeSerializer})
    def create(self, request, *args, **kwargs):
        body = s.EmployeeCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = dict(body.validated_data)
        company, branch = _scope(request, d.pop("company"), d.pop("branch"))
        e = emp_svc.create_employee(actor=request.user, company=company, branch=branch, **d)
        return Response(self._out(e), status=status.HTTP_201_CREATED)

    @extend_schema(request=s.EmployeeUpdateSerializer, responses={200: s.EmployeeSerializer})
    def partial_update(self, request, *args, **kwargs):
        body = s.EmployeeUpdateSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        e = self.get_object()
        emp_svc.update_employee(actor=request.user, employee=e, **body.validated_data)
        return Response(self._out(e))


def _comps(rows):
    return [rule_svc.CompIn(r["code"], r["name"], r["kind"], r["calc"], r["rate"], r["amount"], r["taxable"], r["pensionable"], r["reduces_taxable"],
                            r["expense_account"], r["liability_account"]) for r in rows]


def _bands(rows):
    return [rule_svc.BandIn(r["lower"], r["upper"] or None, r["rate"]) for r in rows]


class RuleSetViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = PayrollRuleSet, s.RuleSetSerializer
    http_method_names = ["get", "post", "put", "head", "options"]
    permission_map = {"list": "payroll.rules.view", "retrieve": "payroll.rules.view", "create": "payroll.rules.manage", "update": "payroll.rules.manage",
                      "review": "payroll.rules.review", "copy": "payroll.rules.manage"}
    company_level_permissions = True

    def get_queryset(self):
        u = self.request.user
        return (PayrollRuleSet.objects.for_user(u).select_related("reviewed_by")
                .prefetch_related(Prefetch("components", queryset=PayComponent.objects.for_user(u)), Prefetch("bands", queryset=TaxBand.objects.for_user(u))).order_by("-valid_from", "name"))

    def _out(self, rs, code=status.HTTP_200_OK):
        return Response(s.RuleSetSerializer(self.get_queryset().get(pk=rs.pk)).data, status=code)

    @extend_schema(request=s.RuleSetWriteSerializer, responses={201: s.RuleSetSerializer})
    def create(self, request, *args, **kwargs):
        body = s.RuleSetWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, _ = _scope(request, d["company"])
        rs = rule_svc.create_rule_set(actor=request.user, company=company, name=d["name"], valid_from=d["valid_from"], valid_to=d["valid_to"], basic_account_id=d["basic_account"],
                                      basic_taxable=d["basic_taxable"], basic_pensionable=d["basic_pensionable"], annual_fixed_relief=d["annual_fixed_relief"],
                                      annual_relief_percent=d["annual_relief_percent"], source_note=d["source_note"], components=_comps(d["components"]), bands=_bands(d["bands"]))
        return self._out(rs, status.HTTP_201_CREATED)

    @extend_schema(request=s.RuleSetWriteSerializer, responses={200: s.RuleSetSerializer})
    def update(self, request, *args, **kwargs):
        body = s.RuleSetWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        rs = self.get_object()
        rule_svc.update_rule_set(actor=request.user, rule_set=rs, components=_comps(d["components"]), bands=_bands(d["bands"]), name=d["name"], valid_from=d["valid_from"],
                                 valid_to=d["valid_to"], basic_account_id=d["basic_account"], basic_taxable=d["basic_taxable"], basic_pensionable=d["basic_pensionable"],
                                 annual_fixed_relief=d["annual_fixed_relief"], annual_relief_percent=d["annual_relief_percent"], source_note=d["source_note"])
        return self._out(rs)

    @extend_schema(request=None, responses={200: s.RuleSetSerializer})
    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        rs = self.get_object()
        rule_svc.review_rule_set(actor=request.user, rule_set=rs)
        return self._out(rs)

    @extend_schema(request=s.RuleSetCopySerializer, responses={201: s.RuleSetSerializer})
    @action(detail=True, methods=["post"])
    def copy(self, request, pk=None):
        body = s.RuleSetCopySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        rs = self.get_object()
        c = rule_svc.copy_rule_set(actor=request.user, rule_set=rs, name=body.validated_data["name"], valid_from=body.validated_data["valid_from"])
        return self._out(c, status.HTTP_201_CREATED)


class PayRunViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model, serializer_class = PayRun, s.PayRunSerializer
    http_method_names = ["get", "post", "head", "options"]
    permission_map = {"list": "payroll.run.view", "retrieve": "payroll.run.view", "create": "payroll.run.prepare", "calculate": "payroll.run.prepare",
                      "cancel": "payroll.run.prepare", "approve": "payroll.run.approve", "post_run": "payroll.run.post", "pay": "payroll.run.pay", "reverse": "payroll.run.reverse"}

    def get_queryset(self):
        u = self.request.user
        lines = PayslipLine.objects.for_user(u).order_by("pk")
        slips = Payslip.objects.for_user(u).select_related("employee").prefetch_related(Prefetch("lines", queryset=lines)).order_by("employee__code")
        qs = PayRun.objects.for_user(u).select_related("rule_set").prefetch_related(Prefetch("payslips", queryset=slips)).order_by("-period_start", "-pk")
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs

    def _out(self, r, code=status.HTTP_200_OK):
        return Response(s.PayRunSerializer(self.get_queryset().get(pk=r.pk)).data, status=code)

    @extend_schema(request=s.PayRunCreateSerializer, responses={201: s.PayRunSerializer, 200: s.PayRunSerializer})
    def create(self, request, *args, **kwargs):
        body = s.PayRunCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        d = body.validated_data
        company, branch = _scope(request, d["company"], d["branch"])
        rs = PayrollRuleSet.objects.for_user(request.user).filter(pk=d["rule_set"], company_id=company.pk).first()
        if rs is None:
            raise ValidationFailure("Unknown rule set.", code="unknown_rule_set")
        run, created = run_svc.create_run(actor=request.user, company=company, branch=branch, period_start=d["period_start"], period_end=d["period_end"], rule_set=rs, client_key=d["client_key"])
        return self._out(run, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=None, responses={200: s.PayRunSerializer})
    @action(detail=True, methods=["post"])
    def calculate(self, request, pk=None):
        r = self.get_object()
        run_svc.calculate_run(actor=request.user, run=r)
        return self._out(r)

    @extend_schema(request=None, responses={200: s.PayRunSerializer})
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        r = self.get_object()
        run_svc.approve_run(actor=request.user, run=r)
        return self._out(r)

    @extend_schema(request=None, responses={200: s.PayRunSerializer})
    @action(detail=True, methods=["post"], url_path="post")
    def post_run(self, request, pk=None):
        r = self.get_object()
        run_svc.post_run(actor=request.user, run=r)
        return self._out(r)

    @extend_schema(request=s.PayRunPaySerializer, responses={200: s.PayRunSerializer})
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        body = s.PayRunPaySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        r = self.get_object()
        run_svc.pay_run(actor=request.user, run=r, from_account_id=body.validated_data["from_account"])
        return self._out(r)

    @extend_schema(request=s.PayrollReasonSerializer, responses={200: s.PayRunSerializer})
    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        body = s.PayrollReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        r = self.get_object()
        run_svc.reverse_run(actor=request.user, run=r, reason=body.validated_data["reason"])
        return self._out(r)

    @extend_schema(request=s.PayrollReasonSerializer, responses={200: s.PayRunSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        body = s.PayrollReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        r = self.get_object()
        run_svc.cancel_run(actor=request.user, run=r, reason=body.validated_data["reason"])
        return self._out(r)
