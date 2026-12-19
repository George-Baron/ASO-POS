"""Go-live readiness. Reads what the system itself can know (records, settings) and lists, never hides, what only a person can confirm.

Statuses: ``ok`` (a record shows it is done), ``open`` (not done, or not provable from here), ``person`` (needs a person's signature, software cannot
tell). Nothing here changes data, and no secret value is ever returned."""
from __future__ import annotations

from django.conf import settings

from apps.accounting.models import ChartReview, TaxRuleSet
from apps.core.models import ApprovalPolicy, BackupRun, Role, RoleAssignment
from apps.payroll.models import PayrollRuleSet

APPROVAL_DOC_TYPES = ["expense", "period_reopen", "sales_order", "commission_run", "leave_request"]
DEV_KEY_MARK = "dev-only-insecure"


def _item(key: str, title: str, status: str, detail: str) -> dict:
    return {"key": key, "title": title, "status": status, "detail": detail}


def checks(company_id: int) -> list[dict]:
    out: list[dict] = []
    cr = ChartReview.objects.unscoped().filter(company_id=company_id).order_by("-id").first()
    out.append(_item("chart_review", "Accountant reviewed the chart of accounts", "ok" if cr else "open",
                     f"Reviewed by {cr.reviewer_name} on {cr.reviewed_on}." if cr else "No review recorded. Record it in Accounting, Accountant review."))
    tax = list(TaxRuleSet.objects.unscoped().filter(company_id=company_id))
    drafts = [t for t in tax if t.status != "reviewed"]
    out.append(_item("tax_rules", "Tax rules typed in and reviewed by a different person",
                     "open" if (not tax or drafts) else "ok",
                     "No tax rule has been typed in. Needed only if you charge VAT or withhold tax." if not tax else
                     f"{len(drafts)} tax rule(s) still waiting for review." if drafts else f"{len(tax)} tax rule version(s), all reviewed."))
    pay = list(PayrollRuleSet.objects.unscoped().filter(company_id=company_id))
    out.append(_item("payroll_rules", "Payroll rules typed in and reviewed", "ok" if any(p.status == "reviewed" for p in pay) else "open",
                     "A reviewed payroll rule set exists." if any(p.status == "reviewed" for p in pay) else "No reviewed payroll rule set. Needed only if you run payroll here."))
    roles = Role.objects.count()
    people = RoleAssignment.objects.unscoped().filter(company_id=company_id).values("user_id").distinct().count()
    out.append(_item("roles", "Roles chosen and given to more than one person", "ok" if roles > 1 and people > 1 else "open",
                     f"{roles} role(s), {people} person(s) with access." if roles > 1 and people > 1 else "Only one role or one person has access. Preparer and approver must be different people."))
    have = set(ApprovalPolicy.objects.unscoped().filter(company_id=company_id, is_active=True).values_list("doc_type", flat=True))
    missing = [d for d in APPROVAL_DOC_TYPES if d not in have]
    out.append(_item("approval_limits", "Approval limits set", "open" if missing else "ok", f"No approval rule yet for: {', '.join(missing)}." if missing else "Every approval type has a rule."))
    b = BackupRun.objects.filter(status="ok").order_by("-id").first()
    tested = BackupRun.objects.filter(status="ok", test_ok=True).order_by("-id").first()
    out.append(_item("backup_drill", "Backup restored successfully into a scratch database", "ok" if tested else "open",
                     f"Last tested backup: {tested.file_name} on {tested.tested_at:%Y-%m-%d}." if tested else
                     ("A backup exists but has never been test-restored." if b else "No backup recorded. Run the restore drill on the real host.")))
    key = settings.PAYSTACK_SECRET_KEY
    mode = "none" if not key else "test" if key.startswith("sk_test_") else "live"
    out.append(_item("payment_provider", "Payment provider decision", "open" if mode != "live" else "ok",
                     {"none": "No provider key is set. Card payments are off.", "test": "A TEST key is set: card payments run in test mode only. Choose when to go live.",
                      "live": "A live key is set. Confirm a small real payment and its refund before opening to customers."}[mode]))
    out.append(_item("bootstrap_password", "Setup admin password removed from the host", "open" if getattr(settings, "BOOTSTRAP_ADMIN_PASSWORD", "") or _env("BOOTSTRAP_ADMIN_PASSWORD") else "ok",
                     "BOOTSTRAP_ADMIN_PASSWORD is still set. Remove it from the host settings." if _env("BOOTSTRAP_ADMIN_PASSWORD") else "Not set."))
    problems = [p for p, bad in [("DEBUG is on", settings.DEBUG), ("the secret key is the development one", DEV_KEY_MARK in settings.SECRET_KEY),
                                 ("cookies are not secure-only", not settings.SESSION_COOKIE_SECURE), ("HTTPS redirect is off", not settings.SECURE_SSL_REDIRECT)] if bad]
    out.append(_item("host_settings", "Host settings are production-safe", "open" if problems else "ok", ("Problem: " + "; ".join(problems) + ".") if problems else "Debug off, own secret key, secure cookies, HTTPS redirect on."))
    for key_, title in [("doc21", "Run-it-yourself checklist (doc 21) passed on your Windows machine"), ("devices", "Device checks: Android phone, tablet, Safari, 80mm receipt printer, A4 print incl. payslip"),
                        ("uat", "User acceptance testing signed off by your own staff")]:
        out.append(_item(key_, title, "person", "Only a person can confirm this. Sign it on the go-live checklist."))
    return out


def _env(name: str) -> str:
    import os
    return os.environ.get(name, "")


def summary(items: list[dict]) -> dict:
    n = lambda s: sum(1 for i in items if i["status"] == s)  # noqa: E731
    return {"ok": n("ok"), "open": n("open"), "person": n("person"), "ready": n("open") == 0 and n("person") == 0}
