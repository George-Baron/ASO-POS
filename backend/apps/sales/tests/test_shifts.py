"""Till shifts: opening float, counted drawer, expected cash and variance."""

from datetime import UTC, datetime

import pytest
from rest_framework.test import APIClient

from apps.core.exceptions import ValidationFailure
from apps.inventory.tests.test_pricing import ItemIn, levels, live, manager, policy  # noqa: F401
from apps.sales.models import Shift
from apps.sales.services import cashiers
from apps.sales.services import devices as dev
from apps.sales.services import shifts as sh
from apps.sales.tests.conftest import D, L, P, accounts, sell, stocked, till1, till2  # noqa: F401
from apps.sales.tests.test_sync import BOSS, boss_company, client, display_token  # noqa: F401

pytestmark = pytest.mark.django_db
URL = "/api/v1/devices/sync/shifts/"
T = lambda h, m=0: datetime(2026, 11, 15, h, m, tzinfo=UTC)  # noqa: E731


@pytest.fixture
def token(boss, till1, accounts, period):  # noqa: F811
    BOSS["u"] = boss
    cashiers.set_pin(actor=boss, company=boss_company(boss), user=boss, pin="739152")
    return dev.register_device(actor=boss, terminal=till1, kind="terminal", name="Tablet")[1]


def ev(event, sid="s1", at="2026-11-15T08:00:00Z", **kw):
    return {"event": event, "client_shift_id": sid, "cashier": BOSS["u"].pk, "at": at, **kw}


def test_open_then_close_computes_expected_and_variance(boss, till1, sell, v1, over_short):  # noqa: F811
    s, created = sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    assert created and s.closed_at is None
    sell(till1, [L(v1, 2, 10)], [P("cash", 20)], txn="t1", sold_at=T(9))
    sell(till1, [L(v1, 1, 10)], [P("card", 10)], txn="t2", sold_at=T(10))  # card is not in the drawer
    sell(till1, [L(v1, 1, 10)], [P("cash", 10)], txn="t3", sold_at=T(20))  # after close: not counted
    c, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="65", note="short")
    assert (c.expected_cash, c.counted_cash, c.variance) == (D(70), D(65), D(-5))


def test_replays_are_idempotent_and_mismatches_refused(boss, till1):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    _, again = sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    assert again is False
    with pytest.raises(Exception) as e:
        sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="60")
    assert e.value.code == "idempotency_mismatch"
    sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="50")
    _, again = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="50")
    assert again is False
    with pytest.raises(Exception) as e:
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="49")
    assert e.value.code == "already_closed"


def test_one_open_shift_per_till_and_validation(boss, till1, till2):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="0")
    with pytest.raises(Exception) as e:
        sh.open_shift(actor=boss, terminal=till1, client_shift_id="b", opened_at=T(9), opening_float="0")
    assert e.value.code == "shift_already_open"
    sh.open_shift(actor=boss, terminal=till2, client_shift_id="a", opened_at=T(8), opening_float="0")  # another till is fine
    for kw in ({"opening_float": "-1"}, {"opening_float": "1.00001"}, {"opening_float": "x"}):
        with pytest.raises(ValidationFailure):
            sh.open_shift(actor=boss, terminal=till2, client_shift_id="z", opened_at=T(8), **kw)
    with pytest.raises(ValidationFailure):
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(7), counted_cash="0")
    with pytest.raises(ValidationFailure):
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="nope", closed_at=T(9), counted_cash="0")


def test_device_batch_in_order_with_per_event_results(token, till1):  # noqa: F811
    c = client(token)
    r = c.post(URL, {"events": [ev("open", opening_float="20.0000"), ev("close", at="2026-11-15T17:00:00Z", counted_cash="20"),
                                ev("close", sid="ghost", counted_cash="1")]}, format="json").json()["results"]
    assert [x["status"] for x in r] == ["created", "created", "rejected"]
    assert r[1]["variance"] == "0.0000" and r[2]["code"] == "shift_not_found"
    again = c.post(URL, {"events": [ev("open", opening_float="20")]}, format="json").json()["results"]
    assert again[0]["status"] == "duplicate"
    assert Shift.objects.unscoped().count() == 1


def test_device_batch_rejects_bad_input_and_unenrolled_cashier(token, till1, display_token):  # noqa: F811
    c = client(token)
    assert c.post(URL, {"events": [ev("open")]}, format="json").status_code == 400  # float missing
    bad = {**ev("open", opening_float="1"), "cashier": 99999}
    assert c.post(URL, {"events": [bad]}, format="json").json()["results"][0]["code"] == "cashier_not_enrolled"
    assert client(display_token).post(URL, {"events": [ev("open", opening_float="1")]}, format="json").status_code == 403
    assert APIClient().post(URL, {"events": []}, format="json").status_code in (401, 403)


def test_staff_report_needs_permission_and_shows_live_expected(boss, till1, sell, v1):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="10")
    sell(till1, [L(v1, 1, 10)], [P("cash", 10)], txn="t1", sold_at=T(9))
    c = APIClient()
    c.force_authenticate(boss)
    rows = c.get("/api/v1/sales/shifts/?status=open").json()
    rows = rows["results"] if isinstance(rows, dict) else rows
    assert rows[0]["status"] == "open" and rows[0]["expected_now"] == "20.0000" and rows[0]["expected_cash"] is None


# --- doc 30: variance posted, cash in/out, second person ----------------------------------------------
from apps.accounting.models import JournalEntry  # noqa: E402
from apps.sales.services import setup  # noqa: E402


@pytest.fixture
def over_short(boss, company, accounts, coa, period):  # noqa: F811
    from apps.accounting.models import Account
    a = Account.objects.unscoped().create(company=company, code="5900", name="Cash over and short", type="expense", parent=coa["5000"], is_postable=True)
    setup.set_optional_account(actor=boss, company=company, role="cash_over_short", account=a)
    return a


def lines_of(entry):
    from apps.accounting.models import JournalLine
    return sorted((x.account.code, x.debit, x.credit) for x in JournalLine.objects.unscoped().filter(entry=entry).select_related("account"))


def test_a_short_drawer_posts_a_variance_journal_and_says_who_closed(boss, till1, over_short, accounts):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    c, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="45", note="short")
    assert c.variance == D(-5) and c.closed_by_id == boss.pk
    e = JournalEntry.objects.unscoped().get(pk=c.variance_entry_id)
    assert (e.source_type, e.source_id) == ("shift_variance", str(c.pk))
    assert lines_of(e) == [("1100", D(0), D(5)), ("5900", D(5), D(0))]  # cash down, expense up


def test_an_over_drawer_posts_the_other_way_and_a_replay_posts_nothing_more(boss, till1, over_short, accounts):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    c, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="53")
    assert lines_of(JournalEntry.objects.unscoped().get(pk=c.variance_entry_id)) == [("1100", D(3), D(0)), ("5900", D(0), D(3))]
    sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="53")
    assert JournalEntry.objects.unscoped().filter(source_type="shift_variance").count() == 1


def test_a_balanced_drawer_posts_nothing(boss, till1, over_short, accounts):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    c, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="50")
    assert c.variance == 0 and c.variance_entry_id is None


def test_a_difference_cannot_close_until_the_over_short_account_is_set(boss, till1, accounts, period):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    with pytest.raises(Exception) as e:
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="45")
    assert e.value.code == "over_short_account_missing"
    assert Shift.objects.unscoped().get().closed_at is None  # still open: the difference is never dropped
    sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="50")  # no difference: fine


def test_a_closed_period_refuses_the_variance_posting_and_the_shift_stays_open(boss, till1, over_short, accounts):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    with pytest.raises(Exception) as e:
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=datetime(2027, 3, 1, 9, tzinfo=UTC), counted_cash="45")
    assert e.value.code in {"period_closed", "no_period"}
    assert Shift.objects.unscoped().get().closed_at is None


def test_cash_in_and_out_count_toward_expected_cash_with_a_reason_and_replay_safely(boss, till1, over_short, accounts):  # noqa: F811
    s, _ = sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    sh.record_cash_movement(actor=boss, terminal=till1, client_shift_id="a", client_move_id="m1", kind="in", amount="20", reason="Change from safe", moved_at=T(9))
    sh.record_cash_movement(actor=boss, terminal=till1, client_shift_id="a", client_move_id="m2", kind="out", amount="5", reason="Bought water", moved_at=T(10))
    _, again = sh.record_cash_movement(actor=boss, terminal=till1, client_shift_id="a", client_move_id="m1", kind="in", amount="20", reason="Change from safe", moved_at=T(9))
    assert again is False
    with pytest.raises(Exception) as e:
        sh.record_cash_movement(actor=boss, terminal=till1, client_shift_id="a", client_move_id="m1", kind="in", amount="21", reason="Change from safe", moved_at=T(9))
    assert e.value.code == "idempotency_mismatch"
    with pytest.raises(Exception) as e:
        sh.record_cash_movement(actor=boss, terminal=till1, client_shift_id="a", client_move_id="m3", kind="out", amount="5", reason="  ", moved_at=T(10))
    assert e.value.code == "reason_required"
    c, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="65")
    assert c.expected_cash == D(65) and c.variance == 0  # 50 + 20 - 5


def test_cash_cannot_move_on_a_closed_or_unknown_shift(boss, till1, accounts):  # noqa: F811
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="50")
    for sid, code in (("a", "shift_closed"), ("zz", "shift_not_found")):
        with pytest.raises(Exception) as e:
            sh.record_cash_movement(actor=boss, terminal=till1, client_shift_id=sid, client_move_id="m1", kind="in", amount="1", reason="x", moved_at=T(18))
        assert e.value.code == code


def test_above_the_company_limit_a_second_person_must_approve_the_close(boss, company, till1, over_short, accounts, make_user, grant, roles, branch_a):  # noqa: F811
    setup.set_till_rules(actor=boss, company=company, shift_variance_limit="2")
    boss2 = make_user("second@x.com")
    grant(boss2, roles["admin"], company)
    cashier = make_user("cashier@x.com")
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="a", opened_at=T(8), opening_float="50")
    with pytest.raises(Exception) as e:
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="45")
    assert e.value.code == "second_person_required"
    with pytest.raises(Exception) as e:  # the closer cannot approve themselves
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="45", approved_by=boss)
    assert e.value.code == "second_person_required"
    with pytest.raises(Exception) as e:  # someone without the approve permission cannot approve
        sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="45", approved_by=cashier)
    assert e.value.code in {"second_person_required", "permission_denied"}
    c, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="a", closed_at=T(17), counted_cash="45", approved_by=boss2)
    assert c.approved_by_id == boss2.pk and c.closed_by_id == boss.pk
    # inside the limit no second person is needed
    sh.open_shift(actor=boss, terminal=till1, client_shift_id="b", opened_at=T(18), opening_float="10")
    ok, _ = sh.close_shift(actor=boss, terminal=till1, client_shift_id="b", closed_at=T(19), counted_cash="9")
    assert ok.approved_by_id is None


def test_till_rules_need_their_permission_and_sensible_numbers(boss, company, make_user, grant, roles):
    for bad in ({"shift_variance_limit": "-1"}, {"loyalty_value_per_point": "x"}, {"loyalty_offline_daily_cap": "-3"}, {"loyalty_offline_daily_cap": "1.5"}):
        with pytest.raises(Exception) as e:
            setup.set_till_rules(actor=boss, company=company, **bad)
        assert e.value.code in {"bad_variance_limit", "bad_point_value", "bad_cap"}
    nobody = make_user("n@x.com")
    from apps.core.exceptions import PermissionFailure
    with pytest.raises(PermissionFailure):
        setup.set_till_rules(actor=nobody, company=company, loyalty_value_per_point="1")
    assert setup.till_rules(company.pk) == {"shift_variance_limit": None, "loyalty_value_per_point": "0", "loyalty_offline_daily_cap": 0}


def test_the_till_syncs_cash_in_out_and_a_second_persons_approval_and_replays_safely(token, boss, company, over_short, make_user, grant, roles):  # noqa: F811
    setup.set_till_rules(actor=boss, company=company, shift_variance_limit="1")
    second = make_user("second@x.com")
    grant(second, roles["admin"], company)
    c = client(token)
    r = c.post(URL, {"events": [ev("open", opening_float="50"), ev("cash_in", client_move_id="m1", amount="10", reason="Float top-up", at="2026-11-15T09:00:00Z"),
                                ev("cash_out", client_move_id="m2", amount="3", reason="", at="2026-11-15T10:00:00Z")]}, format="json").json()["results"]
    assert [x["status"] for x in r] == ["created", "created", "rejected"] and r[2]["code"] == "reason_required"
    again = c.post(URL, {"events": [ev("cash_in", client_move_id="m1", amount="10", reason="Float top-up", at="2026-11-15T09:00:00Z")]}, format="json").json()["results"]
    assert again[0]["status"] == "duplicate"
    no = c.post(URL, {"events": [ev("close", at="2026-11-15T17:00:00Z", counted_cash="55")]}, format="json").json()["results"][0]
    assert no["status"] == "rejected" and no["code"] == "second_person_required"
    ok = c.post(URL, {"events": [ev("close", at="2026-11-15T17:00:00Z", counted_cash="55", approver=second.pk)]}, format="json").json()["results"][0]
    assert ok["status"] == "created" and ok["expected_cash"] == "60.0000" and ok["variance"] == "-5.0000"
    assert Shift.objects.unscoped().get().approved_by_id == second.pk


def test_a_cashier_whose_role_is_at_another_branch_cannot_open_this_till(boss, company, till1, make_user, grant, roles, branch_b):  # noqa: F811
    from apps.core.exceptions import PermissionFailure

    outsider = make_user("outsider@x.com")
    grant(outsider, roles["admin"], company, branch_b)  # full rights, but only at branch B
    with pytest.raises(PermissionFailure):
        sh.open_shift(actor=outsider, terminal=till1, client_shift_id="z", opened_at=T(8), opening_float="0")
    assert not Shift.objects.unscoped().filter(client_shift_id="z").exists()
