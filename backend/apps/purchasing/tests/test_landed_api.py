"""Landed cost API."""

import pytest

from apps.purchasing.tests.conftest import *  # noqa: F401,F403
from apps.purchasing.tests.test_receiving import RL, grn

pytestmark = pytest.mark.django_db


def test_add_replay_and_reverse_over_the_api(api_as, boss, company, po, loc_a1, accounts, coa, v1, v2):
    r = grn(boss, po, loc_a1, [RL(v1, 10), RL(v2, 5)])
    a = api_as(boss)
    body = {"company": company.pk, "receipt": r.pk, "client_key": "k1", "charge_type": "freight", "method": "value", "amount": "120", "credit_account": coa["2100"].pk}
    first, again = a.post("/api/v1/purchasing/landed-costs/", body, format="json"), a.post("/api/v1/purchasing/landed-costs/", body, format="json")
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    assert first.json()["inventory_value"] == "120.0000" and len(first.json()["lines"]) == 2 and first.json()["receipt_reference"] == r.reference
    listed = a.get(f"/api/v1/purchasing/landed-costs/?receipt={r.pk}").json()["results"]
    assert [x["id"] for x in listed] == [first.json()["id"]]
    rev = a.post(f"/api/v1/purchasing/landed-costs/{first.json()['id']}/reverse/", {"reason": "oops"}, format="json")
    assert rev.status_code == 200 and rev.json()["reversed"] is True and rev.json()["reversal_reason"] == "oops"


def test_a_viewer_cannot_add_landed_cost(api_as, make_user, grant, roles, company, po, boss, loc_a1, accounts, coa, v1):
    r = grn(boss, po, loc_a1, [RL(v1, 10)])
    u = make_user("v@x.com")
    grant(u, roles["viewer"], company)
    resp = api_as(u).post("/api/v1/purchasing/landed-costs/", {"company": company.pk, "receipt": r.pk, "client_key": "k", "charge_type": "freight", "method": "value",
                                                                 "amount": "1", "credit_account": coa["2100"].pk}, format="json")
    assert resp.status_code == 403
