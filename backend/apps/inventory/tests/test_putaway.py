"""Putaway rules: which bin an item goes in, capacity limits, and suggestions that never overfill a bin."""

from decimal import Decimal

import pytest

from apps.core.exceptions import Conflict, PermissionFailure, ValidationFailure
from apps.core.models import StockLocation
from apps.inventory.services import putaway as pw
from apps.inventory.tests.conftest import receive

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def loc_a3(company, branch_a, wh_a):
    return StockLocation.objects.unscoped().create(company=company, branch=branch_a, warehouse=wh_a, code="A3", name="A3")


def rule(boss, company, branch_a, v, loc, **kw):
    return pw.create_rule(actor=boss, company=company, branch=branch_a, variant_id=v.pk, location_id=loc.pk, **kw)


def ask(boss, company, branch_a, v, q):
    return pw.suggest(actor=boss, company=company, branch=branch_a, variant_id=v.pk, quantity=q)


def test_a_suggestion_with_no_rule_places_nothing_and_says_so(boss, company, branch_a, v1):
    r = ask(boss, company, branch_a, v1, "5")
    assert r["placements"] == [] and r["unplaced"] == D(5) and r["has_rules"] is False


def test_an_unlimited_bin_takes_everything(boss, company, branch_a, v1, loc_a1):
    rule(boss, company, branch_a, v1, loc_a1)
    r = ask(boss, company, branch_a, v1, "50")
    assert [(p.code, p.quantity) for p in r["placements"]] == [("A1", D(50))] and r["unplaced"] == D(0)


def test_capacity_counts_what_is_already_in_the_bin_and_the_rest_goes_to_the_next_bin(boss, company, branch_a, v1, loc_a1, loc_a2, move):
    receive(move, v1, loc_a1, 7, 6)
    rule(boss, company, branch_a, v1, loc_a1, priority=1, max_quantity="10")
    rule(boss, company, branch_a, v1, loc_a2, priority=2, max_quantity="20")
    r = ask(boss, company, branch_a, v1, "15")
    assert [(p.code, p.quantity) for p in r["placements"]] == [("A1", D(3)), ("A2", D(12))] and r["unplaced"] == D(0)


def test_what_does_not_fit_anywhere_is_reported_not_forced(boss, company, branch_a, v1, loc_a1, loc_a2):
    rule(boss, company, branch_a, v1, loc_a1, max_quantity="4")
    rule(boss, company, branch_a, v1, loc_a2, priority=20, max_quantity="3")
    r = ask(boss, company, branch_a, v1, "10")
    assert sum(p.quantity for p in r["placements"]) == D(7) and r["unplaced"] == D(3)


def test_a_full_bin_is_skipped_and_lower_priority_numbers_come_first(boss, company, branch_a, v1, loc_a1, loc_a2, move):
    receive(move, v1, loc_a1, 10, 6)
    rule(boss, company, branch_a, v1, loc_a1, priority=5, max_quantity="10")
    rule(boss, company, branch_a, v1, loc_a2, priority=1)
    assert [p.code for p in ask(boss, company, branch_a, v1, "3")["placements"]] == ["A2"]


def test_an_inactive_bin_is_never_suggested(boss, company, branch_a, v1, loc_a1, loc_a2):
    rule(boss, company, branch_a, v1, loc_a1, priority=1)
    rule(boss, company, branch_a, v1, loc_a2, priority=2)
    StockLocation.objects.unscoped().filter(pk=loc_a1.pk).update(is_active=False)
    assert [p.code for p in ask(boss, company, branch_a, v1, "3")["placements"]] == ["A2"]


def test_rules_are_for_bins_of_this_branch_and_not_duplicated(boss, company, branch_a, v1, loc_a1, loc_b1, wh_a):
    zone = StockLocation.objects.unscoped().create(company=company, branch=branch_a, warehouse=wh_a, code="Z1", name="Zone", kind="zone")
    with pytest.raises(ValidationFailure) as e:
        rule(boss, company, branch_a, v1, zone)
    assert e.value.code == "not_a_bin"
    with pytest.raises(ValidationFailure) as e:
        rule(boss, company, branch_a, v1, loc_b1)
    assert e.value.code == "bad_location"
    rule(boss, company, branch_a, v1, loc_a1)
    with pytest.raises(Conflict) as e:
        rule(boss, company, branch_a, v1, loc_a1)
    assert e.value.code == "duplicate_rule"


def test_capacity_must_be_a_positive_number(boss, company, branch_a, v1, loc_a1):
    with pytest.raises(ValidationFailure) as e:
        rule(boss, company, branch_a, v1, loc_a1, max_quantity="0")
    assert e.value.code == "bad_quantity"
    with pytest.raises(ValidationFailure):
        ask(boss, company, branch_a, v1, "-1")


def test_a_rule_can_be_changed_and_removed(boss, company, branch_a, v1, loc_a1):
    r = rule(boss, company, branch_a, v1, loc_a1, max_quantity="5")
    r = pw.update_rule(actor=boss, rule=r, priority=3, max_quantity="")
    assert (r.priority, r.max_quantity) == (3, None)
    pw.delete_rule(actor=boss, rule=r)
    assert ask(boss, company, branch_a, v1, "1")["has_rules"] is False


def test_without_the_permission_nothing_works(make_user, grant, roles, company, branch_a, v1, loc_a1):
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    with pytest.raises(PermissionFailure):
        pw.create_rule(actor=u, company=company, branch=branch_a, variant_id=v1.pk, location_id=loc_a1.pk)
    with pytest.raises(PermissionFailure):
        pw.suggest(actor=u, company=company, branch=branch_a, variant_id=v1.pk, quantity="1")


def test_putaway_over_the_api(api_as, boss, company, branch_a, v1, loc_a1, loc_a2, move):
    receive(move, v1, loc_a1, 7, 6)
    a = api_as(boss)
    body = {"company": company.pk, "branch": branch_a.pk, "variant": v1.pk, "location": loc_a1.pk, "priority": 1, "max_quantity": "10"}
    r = a.post("/api/v1/inventory/putaway-rules/", body, format="json")
    assert r.status_code == 201 and r.json()["location_code"] == "A1" and r.json()["max_quantity"] == "10.0000"
    assert a.post("/api/v1/inventory/putaway-rules/", body, format="json").status_code == 409
    a.post("/api/v1/inventory/putaway-rules/", {**body, "location": loc_a2.pk, "priority": 2, "max_quantity": None}, format="json")
    s = a.get(f"/api/v1/inventory/putaway-suggest/?company={company.pk}&branch={branch_a.pk}&variant={v1.pk}&quantity=15").json()
    assert [(p["code"], p["quantity"]) for p in s["placements"]] == [("A1", "3.0000"), ("A2", "12.0000")] and s["unplaced"] == "0.0000"
    up = a.patch(f"/api/v1/inventory/putaway-rules/{r.json()['id']}/", {"priority": 9}, format="json")
    assert up.status_code == 200 and up.json()["priority"] == 9
    assert a.delete(f"/api/v1/inventory/putaway-rules/{r.json()['id']}/").status_code == 204
    assert len(a.get(f"/api/v1/inventory/putaway-rules/?branch={branch_a.pk}").json()["results"]) == 1
    assert a.get("/api/v1/inventory/putaway-suggest/?company=1").status_code == 400
