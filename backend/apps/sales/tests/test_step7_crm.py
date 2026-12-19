# ruff: noqa: F811
"""Step 7: CRM. Duplicate warning, lead to customer and opportunity in one step, lost needs a reason, a won opportunity opens a quotation."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import Role
from apps.customers.models.customers import Customer
from apps.customers.services import customers as cust_svc
from apps.sales.models import Lead, Opportunity
from apps.sales.services import crm
from apps.sales.services import quotes as qsvc
from apps.sales.tests.conftest import D, accounts, stocked  # noqa: F401

pytestmark = pytest.mark.django_db


def lead(boss, company, name="Ada", phone="0803 000 0001", email="ada@x.com", **kw):
    return crm.create_lead(actor=boss, company=company, name=name, phone=phone, email=email, **kw)


def test_a_lead_needs_a_name_and_a_way_to_reach_them(boss, company):
    with pytest.raises(ValidationFailure) as e:
        crm.create_lead(actor=boss, company=company, name="Ada")
    assert e.value.code == "contact_required"
    with pytest.raises(ValidationFailure):
        crm.create_lead(actor=boss, company=company, name=" ", phone="1")


def test_the_same_phone_or_email_warns_and_the_person_can_confirm(boss, company):
    first = lead(boss, company)
    with pytest.raises(Conflict) as e:
        lead(boss, company, name="Ada again", phone="+234 803 000 0001", email="other@x.com")  # +234 and a leading 0 are the same phone
    assert e.value.code == "duplicate_warning" and e.value.extra["matches"][0]["id"] == first.pk
    with pytest.raises(Conflict):
        lead(boss, company, name="Ada mail", phone="08099999999", email="ADA@x.com")  # email, any case
    again = lead(boss, company, name="Ada again", phone="08030000001", email="o@x.com", confirm_duplicate=True)
    assert again.pk != first.pk


def test_an_existing_customer_also_triggers_the_warning(boss, company):
    cust_svc.create_customer(actor=boss, company=company, name="Known Ltd", phone="08031112222", email="known@x.com")
    with pytest.raises(Conflict) as e:
        lead(boss, company, name="Someone", phone="0803 111 2222", email="")
    assert e.value.extra["matches"][0]["kind"] == "customer"


def test_a_lead_becomes_a_customer_and_an_opportunity_in_one_step(boss, company):
    ld = lead(boss, company)
    cust, opp = crm.convert_lead(actor=boss, lead=ld, title="Shop fit-out", expected_value="500000")
    ld.refresh_from_db()
    assert ld.status == "converted" and ld.customer_id == cust.pk
    assert Customer.objects.unscoped().get(pk=cust.pk).name == "Ada"
    assert (opp.customer_id, opp.lead_id, opp.status, opp.expected_value) == (cust.pk, ld.pk, "open", D(500000))
    with pytest.raises(Conflict):
        crm.convert_lead(actor=boss, lead=ld, title="again")


def test_a_failed_conversion_leaves_nothing_behind(boss, company):
    cust_svc.create_customer(actor=boss, company=company, name="Known", phone="08031112222")
    ld = lead(boss, company, name="Dup", phone="08031112222", email="", confirm_duplicate=True)
    with pytest.raises(Conflict):  # the customer service refuses a second customer with that phone
        crm.convert_lead(actor=boss, lead=ld, title="x")
    ld.refresh_from_db()
    assert ld.status == "new" and Opportunity.objects.unscoped().count() == 0 and Customer.objects.unscoped().count() == 1
    cust, _ = crm.convert_lead(actor=boss, lead=ld, title="x", existing_customer_id=Customer.objects.unscoped().first().pk)  # or join the known one
    assert Customer.objects.unscoped().count() == 1 and cust.name == "Known"


def test_lost_needs_a_reason_for_leads_and_opportunities(boss, company):
    ld = lead(boss, company)
    with pytest.raises(ValidationFailure) as e:
        crm.lose_lead(actor=boss, lead=ld, reason=" ")
    assert e.value.code == "reason_required"
    crm.lose_lead(actor=boss, lead=ld, reason="Chose a competitor")
    ld.refresh_from_db()
    assert ld.status == "lost" and ld.lost_reason == "Chose a competitor"
    with pytest.raises(Conflict):
        crm.advance_lead(actor=boss, lead=ld, to="qualified")
    c = cust_svc.create_customer(actor=boss, company=company, name="K", phone="08035556666")
    opp = crm.create_opportunity(actor=boss, company=company, customer_id=c.pk, title="T")
    with pytest.raises(ValidationFailure):
        crm.lose_opportunity(actor=boss, opp=opp, reason="")
    assert crm.lose_opportunity(actor=boss, opp=opp, reason="Price").status == "lost"
    with pytest.raises(Conflict):
        crm.win_opportunity(actor=boss, opp=opp)


def test_lead_status_only_moves_forward(boss, company):
    ld = lead(boss, company)
    crm.advance_lead(actor=boss, lead=ld, to="contacted")
    with pytest.raises(Conflict):
        crm.advance_lead(actor=boss, lead=ld, to="new")
    crm.advance_lead(actor=boss, lead=ld, to="qualified")


def test_a_won_opportunity_opens_one_quotation_for_its_customer(boss, company, branch_a, v1, stocked):
    c = cust_svc.create_customer(actor=boss, company=company, name="Big Buyer", phone="08037778888")
    opp = crm.create_opportunity(actor=boss, company=company, customer_id=c.pk, title="Deal")
    lines = [qsvc.DocLineIn(v1.pk, D(2), D(100))]
    with pytest.raises(Conflict) as e:
        crm.open_quotation(actor=boss, opp=opp, branch=branch_a, lines=lines, valid_until=timezone.localdate() + timedelta(days=7))
    assert e.value.code == "not_won"
    crm.win_opportunity(actor=boss, opp=opp)
    q, created = crm.open_quotation(actor=boss, opp=opp, branch=branch_a, lines=lines, valid_until=timezone.localdate() + timedelta(days=7))
    assert created and q.customer_name == "Big Buyer" and q.customer_id == c.pk and q.status == "draft"
    again, created2 = crm.open_quotation(actor=boss, opp=opp, branch=branch_a, lines=lines, valid_until=timezone.localdate() + timedelta(days=7))
    assert again.pk == q.pk and not created2


def test_crm_needs_the_permission(boss, company, make_user, grant):
    nobody = grant(make_user("crm@x.com"), Role.objects.create(name="CrmNone", permissions=["sales.crm.view"]), company).user
    with pytest.raises(PermissionFailure):
        crm.create_lead(actor=nobody, company=company, name="X", phone="0801")
    assert Lead.objects.unscoped().count() == 0
