"""The report builder. Each metric is defined once, here, with the permission it needs and the record it reads. A report's total is the sum of its rows, and those rows are read from
the ledger, the stock layers, the pay runs or the sales, so the total is the figure those records show."""
from __future__ import annotations

import calendar
import csv
import io
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounting.models import JournalLine
from apps.core.exceptions import Conflict, NotFound, ValidationFailure
from apps.core.services import audit, rbac
from apps.reports.models import ReportDefinition, ReportSchedule
from apps.reports.selectors import more, reports

ZERO = Decimal(0)
Q4 = Decimal("0.0001")
MANAGE = "reports.builder.manage"


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    perm: str
    groupings: tuple[str, ...]
    reads: str  # in plain words: which record the figures come from
    run: Callable[..., list[tuple[str, str, Decimal]]]  # -> [(key, label, value)]


def _month(d: date) -> str:
    return d.strftime("%Y-%m")


def _ledger(user, company_id, d1, d2, branch_id, group_by, account_types, sign):
    qs = JournalLine.objects.for_user(user).filter(entry__company_id=company_id, entry__entry_date__gte=d1, entry__entry_date__lte=d2, account__type__in=account_types)
    if branch_id:
        qs = qs.filter(entry__branch_id=branch_id)
    out: dict[str, list] = defaultdict(lambda: [ZERO, ""])
    for entry_date, br, acct, aname, dr, cr in qs.values_list("entry__entry_date", "entry__branch__name", "account__code", "account__name", "debit", "credit"):
        k, lab = {"month": (_month(entry_date), _month(entry_date)), "branch": (br or "Head office", br or "Head office"), "account": (acct, f"{acct} {aname}")}[group_by]
        out[k][0] += (cr - dr) * sign
        out[k][1] = lab
    return [(k, v[1], v[0].quantize(Q4)) for k, v in sorted(out.items())]


def _revenue(user, company_id, d1, d2, branch_id, group_by):
    return _ledger(user, company_id, d1, d2, branch_id, group_by, ["income"], 1)


def _expenses(user, company_id, d1, d2, branch_id, group_by):
    return _ledger(user, company_id, d1, d2, branch_id, group_by, ["expense"], -1)


def _stock(user, company_id, d1, d2, branch_id, group_by):  # stock is "as of now": the period does not apply
    r = reports.stock_valuation(user, company_id, branch_id)
    out: dict[str, list] = defaultdict(lambda: [ZERO, ""])
    for row in r["rows"]:
        k, lab = (str(row["branch"]), row["branch_name"]) if group_by == "branch" else (row["sku"], f"{row['sku']} {row['name']}")
        out[k][0] += row["value"]
        out[k][1] = lab
    return [(k, v[1], v[0].quantize(Q4)) for k, v in sorted(out.items())]


def _payroll(field):
    def run(user, company_id, d1, d2, branch_id, group_by):
        out: dict[str, list] = defaultdict(lambda: [ZERO, ""])
        for r in more.payroll_cost(user, company_id, d1, d2, branch_id)["rows"]:
            k, lab = (_month(r["period_start"]), _month(r["period_start"])) if group_by == "month" else (r["branch_name"], r["branch_name"])
            out[k][0] += r[field]
            out[k][1] = lab
        return [(k, v[1], v[0].quantize(Q4)) for k, v in sorted(out.items())]
    return run


def _sales(user, company_id, d1, d2, branch_id, group_by):
    out: dict[str, list] = defaultdict(lambda: [ZERO, ""])
    for r in reports.sales_summary(user, company_id, d1, d2, branch_id)["rows"]:
        k = {"day": str(r["date"]), "month": _month(r["date"])}[group_by]
        out[k][0] += r["net_sales"]
        out[k][1] = k
    return [(k, v[1], v[0].quantize(Q4)) for k, v in sorted(out.items())]


METRICS: dict[str, Metric] = {m.key: m for m in [
    Metric("ledger_revenue", "Income (from the ledger)", "accounting.journal.view", ("month", "branch", "account"), "posted journal lines on income accounts", _revenue),
    Metric("ledger_expenses", "Expenses (from the ledger)", "accounting.journal.view", ("month", "branch", "account"), "posted journal lines on expense accounts", _expenses),
    Metric("stock_value", "Stock value at cost", "reports.stock.view", ("branch", "product"), "the stock cost layers (as at today)", _stock),
    Metric("payroll_net", "Net pay", "reports.payroll.view", ("month", "branch"), "pay runs that are posted or paid", _payroll("net")),
    Metric("payroll_total_cost", "Total payroll cost", "reports.payroll.view", ("month", "branch"), "pay runs that are posted or paid", _payroll("total_cost")),
    Metric("sales_net", "Net sales", "reports.sales.view", ("day", "month"), "till and online sales less returns", _sales),
]}


def resolve_period(kind: str, d1: date | None, d2: date | None, today: date | None = None) -> tuple[date, date]:
    t = today or timezone.localdate()
    if kind == "this_month":
        return t.replace(day=1), t
    if kind == "last_month":
        last = t.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if kind == "last_30_days":
        return t - timedelta(days=29), t
    if kind == "custom" and d1 and d2:
        return d1, d2
    raise ValidationFailure("Choose a period, or both dates for a custom one.", code="bad_period")


def run_report(user, company_id: int, metric: str, group_by: str, d1: date, d2: date, branch_id: int | None = None) -> dict:
    m = METRICS.get(metric)
    if m is None:
        raise ValidationFailure("Unknown measure.", code="unknown_metric")
    rbac.require_company_perm(user, m.perm, company_id)  # the same permission the figure needs anywhere else; nothing is easier to reach through the builder
    if group_by not in m.groupings:
        raise ValidationFailure(f"'{metric}' can be grouped by: {', '.join(m.groupings)}.", code="bad_grouping")
    if d2 < d1 or (d2 - d1).days > 400:
        raise ValidationFailure("Choose a period of at most 400 days, ending after it starts.", code="bad_dates")
    rows = [{"key": k, "label": lab, "value": f"{v:f}"} for k, lab, v in m.run(user, company_id, d1, d2, branch_id, group_by)]
    total = sum((Decimal(r["value"]) for r in rows), ZERO).quantize(Q4)
    return {"metric": m.key, "label": m.label, "reads": m.reads, "group_by": group_by, "date_from": str(d1), "date_to": str(d2), "branch": branch_id, "rows": rows,
            "total": f"{total:f}", "empty": not rows}


def catalogue(user, company_id: int) -> list[dict]:
    return [{"key": m.key, "label": m.label, "groupings": list(m.groupings), "reads": m.reads} for m in METRICS.values() if rbac.has_company_perm(user, m.perm, company_id)]


# ---- exports -----------------------------------------------------------------------------------------------------------
def _safe(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") and not _is_number(s) else s


def _is_number(s: str) -> bool:
    try:
        Decimal(s)
        return True
    except Exception:  # noqa: BLE001
        return False


def to_csv(result: dict) -> bytes:
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow([result["label"], f"{result['date_from']} to {result['date_to']}"])
    w.writerow(["Group", "Value"])
    for r in result["rows"]:
        w.writerow([_safe(r["label"]), r["value"]])
    w.writerow(["Total", result["total"]])
    return b.getvalue().encode()


def to_xlsx(result: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.append([result["label"]])
    ws.append([f"{result['date_from']} to {result['date_to']}", f"Read from: {result['reads']}"])
    ws.append(["Group", "Value"])
    for r in result["rows"]:
        ws.append([_safe(r["label"]), float(r["value"])])
    ws.append(["Total", float(result["total"])])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def to_pdf(result: dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    st = getSampleStyleSheet()
    b = io.BytesIO()
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    data = [["Group", "Value"]] + [[r["label"], f"{Decimal(r['value']):,.2f}"] for r in result["rows"]] + [["Total", f"{Decimal(result['total']):,.2f}"]]
    SimpleDocTemplate(b, pagesize=A4).build([Paragraph(esc(result["label"]), st["Title"]), Paragraph(esc(f"{result['date_from']} to {result['date_to']}. Read from: {result['reads']}."), st["Normal"]),
                                             Spacer(1, 12), Table(data, hAlign="LEFT")])
    return b.getvalue()


EXPORTS = {"csv": (to_csv, "text/csv"), "xlsx": (to_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"), "pdf": (to_pdf, "application/pdf")}


# ---- saved definitions and schedules ------------------------------------------------------------------------------------
def save_definition(*, actor, company, name: str, metric: str, group_by: str, period_kind: str, date_from=None, date_to=None, branch_id=None) -> ReportDefinition:
    rbac.require_company_perm(actor, MANAGE, company.pk)
    m = METRICS.get(metric)
    if m is None or group_by not in m.groupings:
        raise ValidationFailure("Choose a measure and one of its groupings.", code="bad_definition")
    rbac.require_company_perm(actor, m.perm, company.pk)  # you cannot save a report you could not run
    resolve_period(period_kind, date_from, date_to)
    if not (name or "").strip():
        raise ValidationFailure("Give the report a name.", code="name_required")
    try:
        with transaction.atomic():
            d = ReportDefinition.objects.unscoped().create(company=company, name=name.strip()[:120], metric=metric, group_by=group_by, period_kind=period_kind, date_from=date_from, date_to=date_to,
                                                            branch_id=branch_id, created_by=actor)
            audit.record(action="reports.definition.saved", actor=actor, obj=d)
    except IntegrityError:
        raise Conflict("A report with that name exists.", code="duplicate_name") from None
    return d


def run_definition(user, definition: ReportDefinition, today: date | None = None) -> dict:
    d1, d2 = resolve_period(definition.period_kind, definition.date_from, definition.date_to, today)
    return run_report(user, definition.company_id, definition.metric, definition.group_by, d1, d2, definition.branch_id)


def _next(freq: str, frm: date) -> date:
    if freq == "daily":
        return frm + timedelta(days=1)
    if freq == "weekly":
        return frm + timedelta(days=7)
    y, m = (frm.year + frm.month // 12, frm.month % 12 + 1)
    return date(y, m, min(frm.day, calendar.monthrange(y, m)[1]))


def schedule(*, actor, definition: ReportDefinition, frequency: str, first_run: date, file_format: str = "xlsx") -> ReportSchedule:
    rbac.require_company_perm(actor, MANAGE, definition.company_id)
    if frequency not in ("daily", "weekly", "monthly") or file_format not in EXPORTS:
        raise ValidationFailure("Choose daily, weekly or monthly, and csv, xlsx or pdf.", code="bad_schedule")
    s = ReportSchedule.objects.unscoped().create(company_id=definition.company_id, definition=definition, frequency=frequency, file_format=file_format, next_run=first_run, created_by=actor)
    audit.record(action="reports.schedule.created", actor=actor, obj=s)
    return s


def run_due_schedules(today: date | None = None) -> list[dict]:
    """Make every report that is due and save it in the document library, as the person who scheduled it. One failure does not stop the others."""
    from apps.documents.services import library

    today = today or timezone.localdate()
    out = []
    for s in ReportSchedule.objects.unscoped().filter(is_active=True, next_run__lte=today).select_related("definition", "created_by", "company"):
        try:
            with transaction.atomic():
                res = run_definition(s.created_by, s.definition, today)
                fn, _ = EXPORTS[s.file_format]
                doc = library.upload(actor=s.created_by, company=s.company, title=f"{s.definition.name} {today}", category="Scheduled reports",
                                     filename=f"{s.definition.name.replace(' ', '-')}-{today}.{s.file_format}", content=fn(res), linked_type="report_definition", linked_id=str(s.definition_id))
                s.last_document_id, s.last_error, s.last_run_at = doc.pk, "", timezone.now()
                s.next_run = _next(s.frequency, max(s.next_run, today))
                s.save()
            out.append({"schedule": s.pk, "document": doc.pk})
        except Exception as e:  # noqa: BLE001 - record it, carry on with the next schedule
            ReportSchedule.objects.unscoped().filter(pk=s.pk).update(last_error=str(e)[:500])
            out.append({"schedule": s.pk, "error": str(e)[:200]})
    return out


def get_definition(user, pk: int) -> ReportDefinition:
    d = ReportDefinition.objects.unscoped().filter(pk=pk).first()
    if d is None or not rbac.has_company_perm(user, MANAGE, d.company_id):
        raise NotFound("Unknown report.")
    return d
