from decimal import Decimal  # noqa: F401

import pytest
from rest_framework.test import APIClient

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import AuditEvent, Role
from apps.customers.models import Customer, LoyaltyAccount
from apps.customers.selectors import customers as sel
from apps.customers.services import customers as svc

pytestmark = pytest.mark.django_db


def mk(actor, company, name="Ada", phone="0803 123 4567", **kw):
    return svc.create_customer(actor=actor, company=company, name=name, phone=phone, **kw)


def test_create_gives_one_loyalty_account_and_an_audit_row(boss, company):
    c = mk(boss, company)
    assert c.phone_normalised == "+2348031234567" and c.phone == "0803 123 4567"
    acct = LoyaltyAccount.objects.unscoped().get(customer=c)
    assert acct.balance == 0 and LoyaltyAccount.objects.unscoped().count() == 1
    assert AuditEvent.objects.unscoped().filter(action="customers.customer.created").count() == 1


@pytest.mark.parametrize("second", ["08031234567", "+234 803 123 4567", "2348031234567", "0803-123-4567"])
def test_the_same_number_in_any_format_is_refused(boss, company, second):
    first = mk(boss, company)
    with pytest.raises(Conflict) as e:
        mk(boss, company, name="Other", phone=second)
    assert e.value.code == "duplicate_phone" and e.value.extra["customer_id"] == first.pk
    assert Customer.objects.unscoped().count() == 1 and LoyaltyAccount.objects.unscoped().count() == 1


def test_same_number_in_another_company_is_fine(boss, company, other_company, make_user, grant, roles):
    other = other_company
    admin2 = grant(make_user("b2@x.com"), roles["admin"], other).user
    mk(boss, company)
    mk(admin2, other)
    assert Customer.objects.unscoped().count() == 2


def test_customers_without_a_phone_do_not_collide(boss, company):
    mk(boss, company, name="A", phone="")
    mk(boss, company, name="B", phone="")
    assert Customer.objects.unscoped().filter(phone_normalised__isnull=True).count() == 2


def test_bad_input_is_refused(boss, company):
    with pytest.raises(ValidationFailure) as e:
        mk(boss, company, name="  ")
    assert e.value.code == "name_required"
    with pytest.raises(ValidationFailure) as e:
        mk(boss, company, phone="12")
    assert e.value.code == "bad_phone"


def test_update_rechecks_the_phone_but_allows_keeping_your_own(boss, company):
    a, b = mk(boss, company), mk(boss, company, name="Bola", phone="0802 000 1111")
    svc.update_customer(actor=boss, customer=a, phone="+234 803 123 4567", name="Ada O.")
    assert Customer.objects.unscoped().get(pk=a.pk).name == "Ada O."
    with pytest.raises(Conflict) as e:
        svc.update_customer(actor=boss, customer=b, phone="08031234567")
    assert e.value.code == "duplicate_phone"
    svc.update_customer(actor=boss, customer=b, phone="")
    assert Customer.objects.unscoped().get(pk=b.pk).phone_normalised is None


def test_deactivate_keeps_the_record_and_its_number_reserved(boss, company):
    a = mk(boss, company)
    svc.update_customer(actor=boss, customer=a, is_active=False)
    with pytest.raises(Conflict):
        mk(boss, company, name="again")


def test_permissions(make_user, company):
    nobody = make_user("n@x.com")
    with pytest.raises(PermissionFailure):
        mk(nobody, company)


def test_branch_staff_see_customers_company_wide_but_only_with_the_permission(boss, clerk, make_user, grant, company, branch_a,
                                                                               branch_b):
    c = mk(boss, company)
    assert [x.pk for x in sel.list_customers(clerk, company.pk)] == [c.pk]  # a branch-A user sees a company customer
    b_clerk = grant(make_user("bclerk@x.com"), Role.objects.get(name="CustomerClerk"), company, branch_b).user
    assert [x.pk for x in sel.list_customers(b_clerk, company.pk)] == [c.pk]  # ...and so does a branch-B user
    viewer_without = grant(make_user("nov@x.com"), Role.objects.create(name="Other", permissions=["catalog.product.view"]),
                           company, branch_a).user
    with pytest.raises(PermissionFailure):
        sel.list_customers(viewer_without, company.pk)
    c2 = mk(clerk, company, name="Made by clerk", phone="0805 111 2222")  # a branch user may add a company customer
    assert c2.created_by_id == clerk.pk


def test_other_companies_staff_cannot_see_them(boss, company, other_company, make_user, grant, roles):
    other = other_company
    outsider = grant(make_user("out@x.com"), roles["admin"], other).user
    mk(boss, company)
    assert list(sel.list_customers(outsider, other.pk)) == []
    with pytest.raises(PermissionFailure):
        sel.list_customers(outsider, company.pk)


def test_search_and_duplicate_check(boss, company):
    a = mk(boss, company)
    mk(boss, company, name="Bola", phone="0802 000 1111")
    assert [c.pk for c in sel.list_customers(boss, company.pk, q="ada")] == [a.pk]
    assert [c.pk for c in sel.list_customers(boss, company.pk, q="0803 123")] == [a.pk]
    assert sel.find_by_phone(boss, company.pk, "+2348031234567").pk == a.pk
    assert sel.find_by_phone(boss, company.pk, "0809 999 9999") is None


def test_api_create_conflict_list_and_check_phone(boss, clerk, company):
    c = APIClient()
    c.force_authenticate(boss)
    r = c.post("/api/v1/customers/customers/", {"company": company.pk, "name": "Ada", "phone": "0803 123 4567"}, format="json")
    assert r.status_code == 201 and r.json()["phone_normalised"] == "+2348031234567" and r.json()["loyalty_balance"] == 0
    dup = c.post("/api/v1/customers/customers/", {"company": company.pk, "name": "Ada2", "phone": "08031234567"}, format="json")
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate_phone"
    assert c.get(f"/api/v1/customers/customers/check-phone/?company={company.pk}&phone=2348031234567").json()["customer"]["id"] == r.json()["id"]
    assert c.get(f"/api/v1/customers/customers/check-phone/?company={company.pk}&phone=0809 111 2222").json()["customer"] is None
    cc = APIClient()
    cc.force_authenticate(clerk)
    assert len(cc.get("/api/v1/customers/customers/").json()["results"]) == 1
    assert cc.patch(f"/api/v1/customers/customers/{r.json()['id']}/", {"name": "Ada Z"}, format="json").status_code == 200
