"""Staff endpoints for Step 7: customer credit, delivery zones, sales reps and commission, leads and opportunities."""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import NotFound, ValidationFailure
from apps.core.models import Branch, Company, User
from apps.core.services import rbac
from apps.sales.models import (
    CommissionAccounts,
    CommissionRun,
    CreditTerms,
    DeliveryZone,
    Lead,
    Opportunity,
    SalesRep,
)
from apps.sales.services import commission as cm
from apps.sales.services import credit, crm, delivery
from apps.sales.services.quotes import DocLineIn


def _company(request, value, perm: str) -> Company:
    c = Company.objects.for_user(request.user).filter(pk=value).first() if str(value).isdigit() else None
    if c is None:
        raise ValidationFailure("Unknown company.", code="unknown_company")
    rbac.require_perm(request.user, perm, c.pk)
    return c


def _by_id(model, company, pk, what):
    row = model.objects.unscoped().filter(pk=pk, company=company).first()
    if row is None:
        raise NotFound(f"Unknown {what}.")
    return row


class _Company(serializers.Serializer):
    company = serializers.IntegerField()


# ---- credit ---------------------------------------------------------------------------------------------------------
class CreditIn(_Company):
    customer = serializers.IntegerField()
    credit_limit = serializers.CharField(max_length=30)
    terms_days = serializers.IntegerField()


class CreditHoldIn(_Company):
    customer = serializers.IntegerField()
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


def _terms_out(t: CreditTerms) -> dict:
    t.refresh_from_db()  # show the stored (rounded) values
    return {"id": t.pk, "customer": t.customer_id, "credit_limit": str(t.credit_limit), "terms_days": t.terms_days, "on_hold": t.on_hold, "hold_reason": t.hold_reason,
            "exposure": f"{credit.exposure(t.company_id, t.customer_id):.4f}"}


class CreditTermsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", int, required=True), OpenApiParameter("customer", int)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), "sales.invoice.view")
        qs = CreditTerms.objects.unscoped().filter(company=c).order_by("customer_id")
        if (cu := request.query_params.get("customer", "")).isdigit():
            qs = qs.filter(customer_id=int(cu))
        return Response({"results": [_terms_out(t) for t in qs[:500]]})

    @extend_schema(request=CreditIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        b = CreditIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], credit.MANAGE)
        return Response(_terms_out(credit.set_terms(actor=request.user, company=c, customer_id=d["customer"], credit_limit=d["credit_limit"], terms_days=d["terms_days"])))


class CreditHoldView(APIView):
    @extend_schema(operation_id="sales_credit_hold_action", request=CreditHoldIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, action):
        b = CreditHoldIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], credit.MANAGE)
        if action == "hold":
            t = credit.hold(actor=request.user, company=c, customer_id=d["customer"], reason=d["reason"])
        elif action == "release":
            t = credit.release(actor=request.user, company=c, customer_id=d["customer"])
        else:
            raise NotFound("Unknown action.")
        return Response(_terms_out(t))


# ---- delivery zones -------------------------------------------------------------------------------------------------
class ZoneIn(_Company):
    name = serializers.CharField(max_length=100)
    fee = serializers.CharField(max_length=30)
    areas = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(required=False, default=True)


def _zone_out(z: DeliveryZone) -> dict:
    z.refresh_from_db()
    return {"id": z.pk, "name": z.name, "areas": z.areas, "fee": str(z.fee), "is_active": z.is_active}


class DeliveryZonesView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), delivery.MANAGE)
        return Response({"results": [_zone_out(z) for z in DeliveryZone.objects.unscoped().filter(company=c).order_by("name")]})

    @extend_schema(request=ZoneIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = ZoneIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], delivery.MANAGE)
        z = delivery.save_zone(actor=request.user, company=c, name=d["name"], fee=d["fee"], areas=d["areas"], is_active=d["is_active"])
        return Response(_zone_out(z), status=status.HTTP_201_CREATED)


class DeliveryZoneView(APIView):
    @extend_schema(request=ZoneIn, responses={200: OpenApiTypes.OBJECT})
    def put(self, request, pk):
        b = ZoneIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], delivery.MANAGE)
        z = _by_id(DeliveryZone, c, pk, "zone")
        return Response(_zone_out(delivery.save_zone(actor=request.user, company=c, name=d["name"], fee=d["fee"], areas=d["areas"], is_active=d["is_active"], zone=z)))


# ---- reps, accounts, commission runs --------------------------------------------------------------------------------
class RepIn(_Company):
    user = serializers.IntegerField()
    rate_percent = serializers.CharField(max_length=20)
    is_active = serializers.BooleanField(required=False, default=True)


class AccountsIn(_Company):
    expense = serializers.IntegerField()
    payable = serializers.IntegerField()


class RunIn(_Company):
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class StepReasonIn(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


def _run_out(r: CommissionRun) -> dict:
    r.refresh_from_db()
    return {"id": r.pk, "reference": r.reference, "period_start": r.period_start, "period_end": r.period_end, "status": r.status, "total": str(r.total), "note": r.note,
            "created_by": r.created_by.email, "posted_on": r.posted_on,
            "lines": [{"rep": ln.rep_id, "rep_name": ln.rep.email, "sales_base": str(ln.sales_base), "returns_base": str(ln.returns_base),
                       "rate_percent": str(ln.rate_percent), "amount": str(ln.amount)} for ln in r.lines.select_related("rep").order_by("rep__email")]}


class RepsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), cm.VIEW)
        return Response({"results": [{"id": r.pk, "user": r.user_id, "email": r.user.email, "name": r.user.full_name, "rate_percent": str(r.rate_percent), "is_active": r.is_active}
                                     for r in SalesRep.objects.unscoped().filter(company=c).select_related("user").order_by("user__email")],
                         "people": [{"id": u.pk, "email": u.email, "name": u.full_name} for u in User.objects.filter(is_active=True).order_by("email")[:300]]})

    @extend_schema(request=RepIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        b = RepIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], cm.MANAGE)
        u = User.objects.filter(pk=d["user"], is_active=True).first()
        if u is None:
            raise ValidationFailure("Unknown person.", code="unknown_user")
        r = cm.set_rep(actor=request.user, company=c, user=u, rate_percent=d["rate_percent"], is_active=d["is_active"])
        r.refresh_from_db()
        return Response({"id": r.pk, "user": r.user_id, "rate_percent": str(r.rate_percent), "is_active": r.is_active})


class CommissionAccountsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), cm.VIEW)
        a = CommissionAccounts.objects.unscoped().filter(company=c).first()
        return Response({"expense": a.expense_id if a else None, "payable": a.payable_id if a else None})

    @extend_schema(request=AccountsIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        b = AccountsIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        a = cm.set_accounts(actor=request.user, company=_company(request, d["company"], cm.MANAGE), expense_id=d["expense"], payable_id=d["payable"])
        return Response({"expense": a.expense_id, "payable": a.payable_id})


class CommissionRunsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), cm.VIEW)
        return Response({"results": [_run_out(r) for r in cm.runs_for(request.user, c.pk)[:100]]})

    @extend_schema(request=RunIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = RunIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], cm.MANAGE)
        return Response(_run_out(cm.calculate_run(actor=request.user, company=c, period_start=d["period_start"], period_end=d["period_end"], note=d["note"])),
                        status=status.HTTP_201_CREATED)


class CommissionRunActionView(APIView):
    @extend_schema(operation_id="sales_commission_run_action", request=StepReasonIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, action):
        run = CommissionRun.objects.unscoped().filter(pk=pk, company__in=Company.objects.for_user(request.user)).first()
        if run is None:
            raise NotFound("Unknown run.")
        b = StepReasonIn(data=request.data)
        b.is_valid(raise_exception=True)
        if action == "submit":
            out = cm.submit_run(actor=request.user, run=run)
        elif action == "post":
            out = cm.post_run(actor=request.user, run=run)
        elif action == "cancel":
            out = cm.cancel_run(actor=request.user, run=run, reason=b.validated_data["reason"])
        else:
            raise NotFound("Unknown action.")
        return Response(_run_out(out))


# ---- CRM -----------------------------------------------------------------------------------------------------------
class LeadIn(_Company):
    name = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    email = serializers.CharField(max_length=254, required=False, allow_blank=True, default="")
    source = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    confirm_duplicate = serializers.BooleanField(required=False, default=False)


class LeadActionIn(serializers.Serializer):
    to = serializers.CharField(max_length=12, required=False, default="")
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    title = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    expected_value = serializers.CharField(max_length=30, required=False, default="0")
    existing_customer = serializers.IntegerField(required=False, allow_null=True, default=None)


class OppIn(_Company):
    customer = serializers.IntegerField()
    title = serializers.CharField(max_length=200)
    expected_value = serializers.CharField(max_length=30, required=False, default="0")


class QuoteLineIn(serializers.Serializer):
    variant = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=20, decimal_places=4)
    unit_price = serializers.DecimalField(max_digits=20, decimal_places=4, required=False, allow_null=True, default=None)


class OppQuoteIn(serializers.Serializer):
    branch = serializers.IntegerField()
    valid_until = serializers.DateField()
    lines = QuoteLineIn(many=True)


def _lead_out(ld: Lead) -> dict:
    return {"id": ld.pk, "name": ld.name, "phone": ld.phone, "email": ld.email, "source": ld.source, "status": ld.status, "lost_reason": ld.lost_reason,
            "customer": ld.customer_id, "created_at": ld.created_at}


def _opp_out(o: Opportunity) -> dict:
    o.refresh_from_db()
    return {"id": o.pk, "title": o.title, "customer": o.customer_id, "lead": o.lead_id, "expected_value": str(o.expected_value), "status": o.status,
            "lost_reason": o.lost_reason, "quotation": o.quotation_id, "quotation_reference": o.quotation.reference if o.quotation_id else None}


class LeadsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), crm.VIEW)
        return Response({"results": [_lead_out(x) for x in Lead.objects.unscoped().filter(company=c).order_by("-id")[:300]]})

    @extend_schema(request=LeadIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = LeadIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], crm.MANAGE)
        ld = crm.create_lead(actor=request.user, company=c, name=d["name"], phone=d["phone"], email=d["email"], source=d["source"],
                             owner=request.user, confirm_duplicate=d["confirm_duplicate"])
        return Response(_lead_out(ld), status=status.HTTP_201_CREATED)


class LeadActionView(APIView):
    @extend_schema(operation_id="sales_lead_action", request=LeadActionIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, action):
        ld = Lead.objects.unscoped().filter(pk=pk, company__in=Company.objects.for_user(request.user)).first()
        if ld is None:
            raise NotFound("Unknown lead.")
        b = LeadActionIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        if action == "advance":
            return Response(_lead_out(crm.advance_lead(actor=request.user, lead=ld, to=d["to"])))
        if action == "lose":
            return Response(_lead_out(crm.lose_lead(actor=request.user, lead=ld, reason=d["reason"])))
        if action == "convert":
            cust, opp = crm.convert_lead(actor=request.user, lead=ld, title=d["title"], expected_value=d["expected_value"], existing_customer_id=d["existing_customer"])
            return Response({"customer": cust.pk, "opportunity": _opp_out(opp)})
        raise NotFound("Unknown action.")


class OpportunitiesView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", int, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        c = _company(request, request.query_params.get("company", ""), crm.VIEW)
        return Response({"results": [_opp_out(x) for x in Opportunity.objects.unscoped().filter(company=c).select_related("quotation").order_by("-id")[:300]]})

    @extend_schema(request=OppIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        b = OppIn(data=request.data)
        b.is_valid(raise_exception=True)
        d = b.validated_data
        c = _company(request, d["company"], crm.MANAGE)
        return Response(_opp_out(crm.create_opportunity(actor=request.user, company=c, customer_id=d["customer"], title=d["title"], expected_value=d["expected_value"])),
                        status=status.HTTP_201_CREATED)


class OpportunityActionView(APIView):
    @extend_schema(operation_id="sales_opportunity_action", request=OppQuoteIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk, action):
        o = Opportunity.objects.unscoped().select_related("quotation").filter(pk=pk, company__in=Company.objects.for_user(request.user)).first()
        if o is None:
            raise NotFound("Unknown opportunity.")
        if action == "win":
            return Response(_opp_out(crm.win_opportunity(actor=request.user, opp=o)))
        if action == "lose":
            r = StepReasonIn(data=request.data)
            r.is_valid(raise_exception=True)
            return Response(_opp_out(crm.lose_opportunity(actor=request.user, opp=o, reason=r.validated_data["reason"])))
        if action == "quotation":
            b = OppQuoteIn(data=request.data)
            b.is_valid(raise_exception=True)
            d = b.validated_data
            branch = Branch.objects.for_user(request.user).filter(pk=d["branch"], company=o.company).first()
            if branch is None:
                raise ValidationFailure("Unknown branch.", code="unknown_branch")
            q, created = crm.open_quotation(actor=request.user, opp=o, branch=branch, valid_until=d["valid_until"],
                                            lines=[DocLineIn(x["variant"], x["quantity"], x["unit_price"]) for x in d["lines"]])
            o.refresh_from_db()
            return Response({"quotation": q.pk, "reference": q.reference, "created": created}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
        raise NotFound("Unknown action.")
