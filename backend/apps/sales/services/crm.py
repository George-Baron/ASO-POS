"""CRM: leads and opportunities. A lead becomes a customer and an opportunity in one step; a possible duplicate (same phone or email) is a
warning the person must confirm; lost needs a reason; a won opportunity opens a quotation."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction

from apps.core.exceptions import Conflict, ValidationFailure
from apps.core.models import Branch, Company
from apps.core.services import audit, rbac
from apps.customers.models.customers import Customer
from apps.customers.services import customers as customer_svc
from apps.sales.models import Lead, Opportunity, Quotation
from apps.sales.services import quotes

MANAGE, VIEW = "sales.crm.manage", "sales.crm.view"
ORDER = ["new", "contacted", "qualified"]


def _digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]  # the last ten digits, so +234 and 0 prefixes match


def _clean(v: str, n: int) -> str:
    return (v or "").strip()[:n]


def find_duplicates(company_id: int, phone: str, email: str) -> list[dict]:
    d, e = _digits(phone), _clean(email, 254).lower()
    out: list[dict] = []
    if len(d) >= 6:
        for ld in Lead.objects.unscoped().filter(company_id=company_id, phone_digits=d).exclude(status="lost"):
            out.append({"kind": "lead", "id": ld.pk, "name": ld.name, "why": "same phone"})
        for c in Customer.objects.unscoped().filter(company_id=company_id, phone_normalised__endswith=d):
            out.append({"kind": "customer", "id": c.pk, "name": c.name, "why": "same phone"})
    if e:
        for ld in Lead.objects.unscoped().filter(company_id=company_id, email__iexact=e).exclude(status="lost"):
            if not any(o["kind"] == "lead" and o["id"] == ld.pk for o in out):
                out.append({"kind": "lead", "id": ld.pk, "name": ld.name, "why": "same email"})
        for c in Customer.objects.unscoped().filter(company_id=company_id, email__iexact=e):
            if not any(o["kind"] == "customer" and o["id"] == c.pk for o in out):
                out.append({"kind": "customer", "id": c.pk, "name": c.name, "why": "same email"})
    return out


def create_lead(*, actor, company: Company, name: str, phone: str = "", email: str = "", source: str = "", owner=None, confirm_duplicate: bool = False) -> Lead:
    rbac.require_perm(actor, MANAGE, company.pk)
    name = _clean(name, 200)
    if not name:
        raise ValidationFailure("A lead needs a name.", code="name_required")
    if not (phone or "").strip() and not (email or "").strip():
        raise ValidationFailure("Give a phone number or an email so the lead can be reached.", code="contact_required")
    dups = find_duplicates(company.pk, phone, email)
    if dups and not confirm_duplicate:
        raise Conflict("This looks like someone we already know. Check, then confirm to add anyway.", code="duplicate_warning", extra={"matches": dups})
    ld = Lead.objects.unscoped().create(company=company, name=name, phone=_clean(phone, 40), phone_digits=_digits(phone), email=_clean(email, 254).lower(),
                                        source=_clean(source, 60), owner=owner, created_by=actor)
    audit.record(action="sales.lead.created", actor=actor, obj=ld, after={"name": name, "duplicates_confirmed": bool(dups)})
    return ld


def advance_lead(*, actor, lead: Lead, to: str) -> Lead:
    rbac.require_perm(actor, MANAGE, lead.company_id)
    with transaction.atomic():
        ld = Lead.objects.unscoped().select_for_update().get(pk=lead.pk)
        if ld.status in ("lost", "converted") or to not in ORDER or ORDER.index(to) <= ORDER.index(ld.status):
            raise Conflict(f"A {ld.status} lead cannot move to {to}.", code="bad_transition")
        ld.status = to
        ld.save(update_fields=["status", "updated_at"])
        audit.record(action="sales.lead.advanced", actor=actor, obj=ld, after={"status": to})
    return ld


def lose_lead(*, actor, lead: Lead, reason: str) -> Lead:
    rbac.require_perm(actor, MANAGE, lead.company_id)
    reason = _clean(reason, 300)
    if not reason:
        raise ValidationFailure("Say why the lead was lost.", code="reason_required")
    with transaction.atomic():
        ld = Lead.objects.unscoped().select_for_update().get(pk=lead.pk)
        if ld.status in ("lost", "converted"):
            raise Conflict(f"A {ld.status} lead cannot be marked lost.", code="bad_transition")
        ld.status, ld.lost_reason = "lost", reason
        ld.save(update_fields=["status", "lost_reason", "updated_at"])
        audit.record(action="sales.lead.lost", actor=actor, obj=ld, after={"reason": reason})
    return ld


def _value(v) -> Decimal:
    try:
        d = Decimal(str(v or 0))
    except (InvalidOperation, ValueError):
        raise ValidationFailure("The expected value must be a number.", code="bad_number") from None
    if not d.is_finite() or d < 0:
        raise ValidationFailure("The expected value cannot be negative.", code="bad_number")
    return d


def convert_lead(*, actor, lead: Lead, title: str, expected_value=0, existing_customer_id: int | None = None) -> tuple[Customer, Opportunity]:
    """One step: the lead becomes a customer (or is joined to one the person picked) and gets an opportunity."""
    rbac.require_perm(actor, MANAGE, lead.company_id)
    title = _clean(title, 200)
    if not title:
        raise ValidationFailure("Give the opportunity a title.", code="title_required")
    value = _value(expected_value)
    with transaction.atomic():
        ld = Lead.objects.unscoped().select_for_update().select_related("company").get(pk=lead.pk)
        if ld.status in ("lost", "converted"):
            raise Conflict(f"A {ld.status} lead cannot be converted.", code="bad_transition")
        if existing_customer_id is not None:
            cust = Customer.objects.unscoped().filter(pk=existing_customer_id, company_id=ld.company_id).first()
            if cust is None:
                raise ValidationFailure("Unknown customer.", code="unknown_customer")
        else:
            cust = customer_svc.create_customer(actor=actor, company=ld.company, name=ld.name, phone=ld.phone, email=ld.email)
        opp = Opportunity.objects.unscoped().create(company=ld.company, title=title, customer_id=cust.pk, lead=ld, expected_value=value, owner=ld.owner or actor, created_by=actor)
        ld.status, ld.customer_id = "converted", cust.pk
        ld.save(update_fields=["status", "customer_id", "updated_at"])
        audit.record(action="sales.lead.converted", actor=actor, obj=ld, after={"customer": cust.pk, "opportunity": opp.pk})
    return cust, opp


def create_opportunity(*, actor, company: Company, customer_id: int, title: str, expected_value=0) -> Opportunity:
    rbac.require_perm(actor, MANAGE, company.pk)
    if not Customer.objects.unscoped().filter(pk=customer_id, company=company).exists():
        raise ValidationFailure("Unknown customer.", code="unknown_customer")
    title = _clean(title, 200)
    if not title:
        raise ValidationFailure("Give the opportunity a title.", code="title_required")
    opp = Opportunity.objects.unscoped().create(company=company, title=title, customer_id=customer_id, expected_value=_value(expected_value), owner=actor, created_by=actor)
    audit.record(action="sales.opportunity.created", actor=actor, obj=opp, after={"title": title})
    return opp


def _close(actor, opp: Opportunity, to: str, reason: str = "") -> Opportunity:
    rbac.require_perm(actor, MANAGE, opp.company_id)
    with transaction.atomic():
        o = Opportunity.objects.unscoped().select_for_update().get(pk=opp.pk)
        if o.status != "open":
            raise Conflict(f"A {o.status} opportunity cannot be changed.", code="bad_transition")
        o.status, o.lost_reason = to, reason
        o.save(update_fields=["status", "lost_reason", "updated_at"])
        audit.record(action=f"sales.opportunity.{to}", actor=actor, obj=o, after={"reason": reason})
    return o


def win_opportunity(*, actor, opp: Opportunity) -> Opportunity:
    return _close(actor, opp, "won")


def lose_opportunity(*, actor, opp: Opportunity, reason: str) -> Opportunity:
    reason = _clean(reason, 300)
    if not reason:
        raise ValidationFailure("Say why the opportunity was lost.", code="reason_required")
    return _close(actor, opp, "lost", reason)


def open_quotation(*, actor, opp: Opportunity, branch: Branch, lines: list[quotes.DocLineIn], valid_until: date) -> tuple[Quotation, bool]:
    """A won opportunity opens a draft quotation for its customer. Asking twice returns the same quotation."""
    rbac.require_perm(actor, MANAGE, opp.company_id)
    o = Opportunity.objects.unscoped().select_related("company").get(pk=opp.pk)
    if o.quotation_id is not None:
        return o.quotation, False
    if o.status != "won":
        raise Conflict("Only a won opportunity opens a quotation.", code="not_won")
    cust = Customer.objects.unscoped().get(pk=o.customer_id)
    q, created = quotes.create_quotation(actor=actor, company=o.company, branch=branch, client_key=f"opp-{o.pk}", customer_name=cust.name, valid_until=valid_until,
                                         lines=lines, customer_id=cust.pk, customer_phone=cust.phone)
    o.quotation = q
    o.save(update_fields=["quotation", "updated_at"])
    audit.record(action="sales.opportunity.quotation_opened", actor=actor, obj=o, after={"quotation": q.reference})
    return q, created
