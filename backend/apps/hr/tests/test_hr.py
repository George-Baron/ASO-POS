"""Step 9 HR: directory without pay, attendance, leave through the approval engine, recruitment, training, appraisals."""
from datetime import UTC, date, datetime

import pytest

from apps.core.exceptions import Conflict, PermissionFailure
from apps.core.models import ApprovalRequest
from apps.core.services import approvals
from apps.hr.models import LeaveRequest
from apps.hr.services import leave as lv
from apps.hr.services import people as pp
from apps.payroll.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db
D = __import__("decimal").Decimal


@pytest.fixture
def approver(make_user, roles, grant, company):
    return grant(make_user("lead@x.com"), roles["approver1"], company).user


@pytest.fixture
def leave_policy(company, boss, roles):
    return approvals.save_policy(actor=boss, policy=None, data={"company": company, "doc_type": "leave_request", "name": "leave", "min_amount": D(0)},
                                 steps=[{"order": 1, "name": "Line manager", "approver_role": roles["approver1"]}])


@pytest.fixture
def annual(company, boss):
    return lv.save_type(actor=boss, company=company, name="Annual leave", days_per_year="10")  # the company's own number


def test_the_directory_never_carries_pay_or_bank_details(api_as, boss, company, staff, make_user, grant, roles):
    r = api_as(boss).get(f"/api/v1/hr/directory/?company={company.pk}")
    row = r.json()["results"][0]
    assert row["full_name"] == "Ada Test" and not ({"monthly_basic", "bank_name", "bank_account"} & set(row))
    from apps.core.models import Role
    hr_only = Role.objects.create(name="HR only", permissions=["hr.directory.view"])
    u = make_user("hr-only@x.com")
    grant(u, hr_only, company)
    assert api_as(u).get(f"/api/v1/hr/directory/?company={company.pk}").status_code == 200
    assert api_as(u).get(f"/api/v1/payroll/employees/?company={company.pk}").status_code == 403  # pay stays behind payroll permissions
    assert api_as(make_user("nobody@x.com")).get(f"/api/v1/hr/directory/?company={company.pk}").status_code in (400, 403)  # fails closed


def test_attendance_is_one_record_a_day_and_a_second_call_closes_it(boss, staff):
    t = lambda h: datetime(2026, 11, 16, h, 0, tzinfo=UTC)  # noqa: E731
    a = pp.clock(actor=boss, employee=staff, work_date=date(2026, 11, 16), clock_in=t(8))
    b = pp.clock(actor=boss, employee=staff, work_date=date(2026, 11, 16), clock_in=t(8), clock_out=t(17))
    assert a.pk == b.pk and b.clock_out == t(17)
    from apps.core.exceptions import ValidationFailure
    with pytest.raises(ValidationFailure):
        pp.clock(actor=boss, employee=staff, work_date=date(2026, 11, 17), clock_in=t(9), clock_out=t(8))


def test_leave_waits_for_someone_else_and_balances_come_from_what_was_approved(boss, approver, staff, annual, leave_policy):
    r = lv.request_leave(actor=boss, employee=staff, leave_type=annual, start_date=date(2026, 12, 1), end_date=date(2026, 12, 5), days="4")
    assert r.status == "pending" and lv.balance(staff, annual, 2026)["remaining"] == "6.00"
    with pytest.raises(PermissionFailure):
        req = ApprovalRequest.objects.unscoped().get(doc_type="leave_request", doc_id=str(r.pk))
        approvals.decide(actor=boss, request_id=req.pk, decision="approve")
    approvals.decide(actor=approver, request_id=req.pk, decision="approve")
    r.refresh_from_db()
    assert r.status == "approved" and lv.balance(staff, annual, 2026)["used"] == "4.00"


def test_a_rejected_request_frees_the_days_and_overlap_and_over_balance_are_refused(boss, approver, staff, annual, leave_policy):
    r = lv.request_leave(actor=boss, employee=staff, leave_type=annual, start_date=date(2026, 12, 1), end_date=date(2026, 12, 9), days="9")
    with pytest.raises(Conflict) as e:
        lv.request_leave(actor=boss, employee=staff, leave_type=annual, start_date=date(2026, 12, 5), end_date=date(2026, 12, 6), days="2")
    assert e.value.code == "leave_overlap"
    with pytest.raises(Conflict) as e2:
        lv.request_leave(actor=boss, employee=staff, leave_type=annual, start_date=date(2026, 12, 20), end_date=date(2026, 12, 22), days="3")
    assert e2.value.code == "leave_balance_exceeded"
    req = ApprovalRequest.objects.unscoped().get(doc_type="leave_request", doc_id=str(r.pk))
    approvals.decide(actor=approver, request_id=req.pk, decision="reject")
    assert LeaveRequest.objects.unscoped().get(pk=r.pk).status == "rejected" and lv.balance(staff, annual, 2026)["remaining"] == "10.00"


def test_without_an_approval_rule_leave_cannot_be_requested(boss, staff, annual):
    with pytest.raises(Conflict) as e:
        lv.request_leave(actor=boss, employee=staff, leave_type=annual, start_date=date(2026, 12, 1), end_date=date(2026, 12, 2), days="1")
    assert e.value.code == "no_approval_policy"
    assert LeaveRequest.objects.unscoped().count() == 0  # nothing half-saved


def test_recruitment_stops_at_the_number_of_openings(boss, company):
    v = pp.open_vacancy(actor=boss, company=company, title="Storekeeper", openings=1)
    a, b = (pp.add_candidate(actor=boss, vacancy=v, full_name=n) for n in ("Ngozi", "Tunde"))
    pp.move_candidate(actor=boss, candidate=a, stage="interview")
    pp.move_candidate(actor=boss, candidate=a, stage="hired")
    with pytest.raises(Conflict) as e:
        pp.move_candidate(actor=boss, candidate=b, stage="hired")
    assert e.value.code == "openings_filled"
    with pytest.raises(Conflict):
        pp.move_candidate(actor=boss, candidate=a, stage="rejected")


def test_training_expiry_comes_from_the_course(boss, company, staff):
    c = pp.save_course(actor=boss, company=company, name="Forklift", valid_months=12)
    r = pp.record_training(actor=boss, employee=staff, course=c, completed_on=date(2026, 1, 31))
    assert r.expires_on == date(2027, 1, 31)


def test_an_appraisal_is_written_by_its_reviewer_and_locked_when_submitted(boss, second, staff):
    a = pp.start_appraisal(actor=boss, employee=staff, period_label="2026 H1")
    with pytest.raises(PermissionFailure):
        pp.write_appraisal(actor=second, appraisal=a, rating=4)
    pp.write_appraisal(actor=boss, appraisal=a, rating=4, strengths="Reliable", submit=True)
    with pytest.raises(Conflict):
        pp.write_appraisal(actor=boss, appraisal=a, rating=2)


def test_appraisals_are_visible_only_to_those_allowed(api_as, boss, company, staff, make_user, grant, roles):
    pp.start_appraisal(actor=boss, employee=staff, period_label="2026 H2")
    assert len(api_as(boss).get(f"/api/v1/hr/appraisals/?company={company.pk}").json()["results"]) == 1
    from apps.core.models import Role
    r = Role.objects.create(name="Dir only", permissions=["hr.directory.view"])
    u = make_user("d@x.com")
    grant(u, r, company)
    assert api_as(u).get(f"/api/v1/hr/appraisals/?company={company.pk}").status_code == 403
