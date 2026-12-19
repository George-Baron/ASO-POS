"""Staff endpoints for Step 8: tax rule sets, expenses, petty cash, fixed assets and depreciation, budgets, manual journals, accountant review."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.models import (
    Account,
    Budget,
    Expense,
    FiscalPeriod,
    FixedAsset,
    JournalEntry,
    PettyCashFund,
    TaxRuleSet,
)
from apps.accounting.services import assets, budgets, expenses, review, taxrules
from apps.accounting.services.posting import JLine, post_manual
from apps.core.exceptions import NotFound, ValidationFailure
from apps.core.models import Branch, Company, User
from apps.core.services import rbac

CO = OpenApiParameter("company", int, required=True)


def _company(request, value, perm: str) -> Company:
    c = Company.objects.for_user(request.user).filter(pk=value).first() if str(value).isdigit() else None
    if c is None:
        raise ValidationFailure("Unknown company.", code="unknown_company")
    rbac.require_perm(request.user, perm, c.pk)
    return c


def _row(request, model, pk, what):
    row = model.objects.unscoped().filter(pk=pk, company__in=Company.objects.for_user(request.user)).first()
    if row is None:
        raise NotFound(f"Unknown {what}.")
    return row


def _branch(company, pk):
    if not pk:
        return None
    b = Branch.objects.unscoped().filter(pk=pk, company=company).first()
    if b is None:
        raise ValidationFailure("Unknown branch.", code="bad_branch")
    return b


class _Co(serializers.Serializer):
    company = serializers.IntegerField()


class FinanceReasonIn(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


# ---- tax rules ------------------------------------------------------------------------------------------------------
class TaxRuleIn(_Co):
    kind = serializers.CharField(max_length=12)
    name = serializers.CharField(max_length=120)
    rate_percent = serializers.CharField(max_length=12)
    effective_from = serializers.DateField()
    source_note = serializers.CharField(max_length=500)
    account = serializers.IntegerField(required=False, allow_null=True)


def _rule(r: TaxRuleSet) -> dict:
    return {"id": r.pk, "kind": r.kind, "name": r.name, "rate_percent": str(r.rate_percent), "effective_from": str(r.effective_from), "source_note": r.source_note,
            "account": r.account_id, "status": r.status, "created_by": r.created_by_id, "reviewed_by": r.reviewed_by_id}


class TaxRulesView(APIView):
    @extend_schema(operation_id="accounting_tax_rules_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), taxrules.VIEW)
        return Response({"results": [_rule(r) for r in taxrules.rules_for(request.user, c.pk)[:500]]})

    @extend_schema(operation_id="accounting_tax_rules_create", request=TaxRuleIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = TaxRuleIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], taxrules.MANAGE)
        r = taxrules.create_rule(actor=request.user, company=c, kind=d["kind"], name=d["name"], rate_percent=d["rate_percent"], effective_from=d["effective_from"],
                                 source_note=d["source_note"], account_id=d.get("account"))
        return Response(_rule(r), status=status.HTTP_201_CREATED)


class TaxRuleReviewView(APIView):
    @extend_schema(operation_id="accounting_tax_rule_review", request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        return Response(_rule(taxrules.review(actor=request.user, rule=_row(request, TaxRuleSet, pk, "rule"))))


# ---- expenses and petty cash ----------------------------------------------------------------------------------------
class ExpenseIn(_Co):
    branch = serializers.IntegerField(required=False, allow_null=True)
    expense_date = serializers.DateField()
    payee = serializers.CharField(max_length=200)
    description = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    account = serializers.IntegerField()
    amount = serializers.CharField(max_length=30)
    pay_from = serializers.IntegerField(required=False, allow_null=True)
    petty_fund = serializers.IntegerField(required=False, allow_null=True)
    receipt_ref = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    no_receipt_reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    wht_rule = serializers.IntegerField(required=False, allow_null=True)


def _exp(e: Expense) -> dict:
    return {"id": e.pk, "reference": e.reference, "expense_date": str(e.expense_date), "payee": e.payee, "description": e.description, "account": e.account_id,
            "account_code": e.account.code, "amount": str(e.amount), "wht_percent": str(e.wht_percent), "wht_amount": str(e.wht_amount), "pay_from": e.pay_from_id,
            "petty_fund": e.petty_fund_id, "receipt_ref": e.receipt_ref, "no_receipt_reason": e.no_receipt_reason, "status": e.status, "created_by": e.created_by_id, "note": e.note}


class ExpensesView(APIView):
    @extend_schema(operation_id="accounting_expenses_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), expenses.VIEW)
        return Response({"results": [_exp(e) for e in expenses.expenses_for(request.user, c.pk)[:500]]})

    @extend_schema(operation_id="accounting_expenses_create", request=ExpenseIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = ExpenseIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], expenses.CREATE)
        e = expenses.create_expense(actor=request.user, company=c, branch=_branch(c, d.get("branch")), expense_date=d["expense_date"], payee=d["payee"], account_id=d["account"],
                                    amount=d["amount"], description=d["description"], pay_from_id=d.get("pay_from"), petty_fund_id=d.get("petty_fund"), receipt_ref=d["receipt_ref"],
                                    no_receipt_reason=d["no_receipt_reason"], wht_rule_id=d.get("wht_rule"))
        return Response(_exp(e), status=status.HTTP_201_CREATED)


class ExpenseActionView(APIView):
    @extend_schema(operation_id="accounting_expense_action", request=FinanceReasonIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, action):
        e = _row(request, Expense, pk, "expense")
        b = FinanceReasonIn(data=request.data)
        b.is_valid(raise_exception=True)
        if action == "submit":
            out = expenses.submit_expense(actor=request.user, expense=e)
        elif action == "post":
            out = expenses.post_expense(actor=request.user, expense=e)
        elif action == "cancel":
            out = expenses.cancel_expense(actor=request.user, expense=e, reason=b.validated_data["reason"])
        else:
            raise NotFound("Unknown action.")
        return Response(_exp(Expense.objects.unscoped().select_related("account").get(pk=out.pk)))


class FundIn(_Co):
    name = serializers.CharField(max_length=100)
    account = serializers.IntegerField()
    custodian = serializers.IntegerField()
    float_amount = serializers.CharField(max_length=30)
    branch = serializers.IntegerField(required=False, allow_null=True)


class ReplenishIn(serializers.Serializer):
    from_account = serializers.IntegerField()
    entry_date = serializers.DateField()


def _fund(f: PettyCashFund) -> dict:
    return {"id": f.pk, "name": f.name, "account": f.account_id, "custodian": f.custodian_id, "custodian_name": f.custodian.full_name or f.custodian.email,
            "float_amount": str(f.float_amount), "balance": str(expenses.balance(f)), "is_active": f.is_active}


class PettyFundsView(APIView):
    @extend_schema(operation_id="accounting_petty_funds_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), expenses.VIEW)
        return Response({"results": [_fund(f) for f in expenses.funds_for(request.user, c.pk)]})

    @extend_schema(operation_id="accounting_petty_funds_create", request=FundIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = FundIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], expenses.PETTY)
        cust = User.objects.filter(pk=d["custodian"]).first()
        if cust is None:
            raise ValidationFailure("Unknown custodian.", code="bad_user")
        f = expenses.create_fund(actor=request.user, company=c, name=d["name"], account_id=d["account"], custodian=cust, float_amount=d["float_amount"], branch=_branch(c, d.get("branch")))
        return Response(_fund(f), status=status.HTTP_201_CREATED)


class PettyReplenishView(APIView):
    @extend_schema(operation_id="accounting_petty_replenish", request=ReplenishIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        f = _row(request, PettyCashFund, pk, "fund")
        b = ReplenishIn(data=request.data)
        b.is_valid(raise_exception=True)
        r = expenses.replenish(actor=request.user, fund=f, from_account_id=b.validated_data["from_account"], entry_date=b.validated_data["entry_date"])
        f.refresh_from_db()
        return Response({"amount": str(r.amount), "fund": _fund(f)})


# ---- assets ---------------------------------------------------------------------------------------------------------
class AssetIn(_Co):
    branch = serializers.IntegerField(required=False, allow_null=True)
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=200)
    cost = serializers.CharField(max_length=30)
    salvage_value = serializers.CharField(max_length=30, required=False, default="0")
    life_months = serializers.IntegerField()
    in_service_date = serializers.DateField()
    asset_account = serializers.IntegerField()
    accumulated_account = serializers.IntegerField()
    expense_account = serializers.IntegerField()


class RetireIn(serializers.Serializer):
    on = serializers.DateField()
    reason = serializers.CharField(max_length=500)


def _asset(a: FixedAsset) -> dict:
    return {"id": a.pk, "code": a.code, "name": a.name, "cost": str(a.cost), "salvage_value": str(a.salvage_value), "life_months": a.life_months, "in_service_date": str(a.in_service_date),
            "accumulated": str(a.accumulated), "book_value": str(a.cost - a.accumulated), "monthly": str(assets.monthly_amount(a)), "status": a.status, "created_by": a.created_by_id}


class AssetsView(APIView):
    @extend_schema(operation_id="accounting_assets_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), assets.VIEW)
        return Response({"results": [_asset(a) for a in assets.assets_for(request.user, c.pk)[:500]]})

    @extend_schema(operation_id="accounting_assets_create", request=AssetIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = AssetIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], assets.MANAGE)
        a = assets.create_asset(actor=request.user, company=c, branch=_branch(c, d.get("branch")), code=d["code"], name=d["name"], cost=d["cost"], salvage_value=d["salvage_value"],
                                life_months=d["life_months"], in_service_date=d["in_service_date"], asset_account_id=d["asset_account"],
                                accumulated_account_id=d["accumulated_account"], expense_account_id=d["expense_account"])
        return Response(_asset(a), status=status.HTTP_201_CREATED)


class AssetActionView(APIView):
    @extend_schema(operation_id="accounting_asset_action", request=RetireIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, action):
        a = _row(request, FixedAsset, pk, "asset")
        if action == "review":
            return Response(_asset(assets.review_asset(actor=request.user, asset=a)))
        if action == "retire":
            b = RetireIn(data=request.data)
            b.is_valid(raise_exception=True)
            return Response(_asset(assets.retire_asset(actor=request.user, asset=a, on=b.validated_data["on"], reason=b.validated_data["reason"])))
        raise NotFound("Unknown action.")


class DepreciationIn(_Co):
    period = serializers.IntegerField()


class DepreciationView(APIView):
    @extend_schema(operation_id="accounting_depreciation_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), assets.VIEW)
        return Response({"results": [{"id": r.pk, "period": r.period_id, "period_name": r.period.name, "total": str(r.total), "journal": r.journal_id} for r in assets.runs_for(request.user, c.pk)[:200]]})

    @extend_schema(operation_id="accounting_depreciation_run", request=DepreciationIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = DepreciationIn(data=request.data)
        b.is_valid(raise_exception=True)
        c = _company(request, b.validated_data["company"], assets.RUN)
        per = FiscalPeriod.objects.unscoped().filter(pk=b.validated_data["period"], company=c).first()
        if per is None:
            raise ValidationFailure("Unknown period.", code="bad_period")
        r = assets.run_depreciation(actor=request.user, company=c, period=per)
        return Response({"id": r.pk, "period": r.period_id, "total": str(r.total), "journal": r.journal_id}, status=status.HTTP_201_CREATED)


# ---- budgets --------------------------------------------------------------------------------------------------------
class BudgetIn(_Co):
    name = serializers.CharField(max_length=120)
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class BudgetLineIn(serializers.Serializer):
    account = serializers.IntegerField()
    branch = serializers.IntegerField(required=False, allow_null=True)
    period = serializers.IntegerField()
    amount = serializers.CharField(max_length=30)


class BudgetLinesIn(serializers.Serializer):
    lines = BudgetLineIn(many=True)


def _budget(b: Budget) -> dict:
    return {"id": b.pk, "name": b.name, "start_date": str(b.start_date), "end_date": str(b.end_date), "status": b.status, "created_by": b.created_by_id}


class BudgetsView(APIView):
    @extend_schema(operation_id="accounting_budgets_list", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), budgets.VIEW)
        return Response({"results": [_budget(b) for b in Budget.objects.unscoped().filter(company=c).order_by("-id")[:200]]})

    @extend_schema(operation_id="accounting_budgets_create", request=BudgetIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = BudgetIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], budgets.MANAGE)
        return Response(_budget(budgets.create_budget(actor=request.user, company=c, name=d["name"], start_date=d["start_date"], end_date=d["end_date"])), status=status.HTTP_201_CREATED)


class BudgetDetailView(APIView):
    @extend_schema(operation_id="accounting_budget_vs_actual", responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk):
        return Response(budgets.vs_actual(request.user, _row(request, Budget, pk, "budget")))

    @extend_schema(operation_id="accounting_budget_lines_set", request=BudgetLinesIn, responses={200: OpenApiTypes.OBJECT})
    def put(self, request, pk):
        b = BudgetLinesIn(data=request.data)
        b.is_valid(raise_exception=True)
        bud = budgets.set_lines(actor=request.user, budget=_row(request, Budget, pk, "budget"), lines=[dict(x) for x in b.validated_data["lines"]])
        return Response(_budget(bud))

    @extend_schema(operation_id="accounting_budget_approve", request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk):
        return Response(_budget(budgets.approve(actor=request.user, budget=_row(request, Budget, pk, "budget"))))


# ---- manual journal, reopen, chart review ---------------------------------------------------------------------------
class ManualLineIn(serializers.Serializer):
    account = serializers.IntegerField()
    debit = serializers.CharField(max_length=30, required=False, default="0")
    credit = serializers.CharField(max_length=30, required=False, default="0")
    description = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class ManualJournalIn(_Co):
    branch = serializers.IntegerField(required=False, allow_null=True)
    entry_date = serializers.DateField()
    memo = serializers.CharField(max_length=500)
    client_key = serializers.CharField(max_length=64)
    lines = ManualLineIn(many=True)


class ManualJournalView(APIView):
    @extend_schema(operation_id="accounting_manual_journal", request=ManualJournalIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        from decimal import Decimal, InvalidOperation
        b = ManualJournalIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], "accounting.journal.post")
        lines = []
        for ln in d["lines"]:
            if not Account.objects.unscoped().filter(pk=ln["account"], company=c).exists():
                raise ValidationFailure("Unknown account.", code="bad_account")
            try:
                lines.append(JLine(ln["account"], debit=Decimal(ln["debit"]), credit=Decimal(ln["credit"]), description=ln["description"]))
            except InvalidOperation:
                raise ValidationFailure("Amounts must be numbers.", code="bad_number") from None
        e = post_manual(actor=request.user, company=c, branch=_branch(c, d.get("branch")), entry_date=d["entry_date"], memo=d["memo"], lines=lines, client_key=d["client_key"])
        e = JournalEntry.objects.unscoped().get(pk=e.pk)
        return Response({"id": e.pk, "reference": e.reference, "total": str(e.total_debit)}, status=status.HTTP_201_CREATED)


class ChartReviewIn(_Co):
    reviewer_name = serializers.CharField(max_length=200)
    reviewed_on = serializers.DateField()
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class ChartReviewView(APIView):
    @extend_schema(operation_id="accounting_chart_review_get", parameters=[CO], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), "accounting.account.view")
        r = review.latest(request.user, c.pk)
        return Response({"reviewed": r is not None, "reviewer_name": r.reviewer_name if r else "", "reviewed_on": str(r.reviewed_on) if r else None, "note": r.note if r else ""})

    @extend_schema(operation_id="accounting_chart_review_record", request=ChartReviewIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = ChartReviewIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], "accounting.account.manage")
        r = review.record_review(actor=request.user, company=c, reviewer_name=d["reviewer_name"], reviewed_on=d["reviewed_on"], note=d["note"])
        return Response({"reviewed": True, "reviewer_name": r.reviewer_name, "reviewed_on": str(r.reviewed_on), "note": r.note}, status=status.HTTP_201_CREATED)
