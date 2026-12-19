"""Store, version, find and (after retention) delete documents."""
from __future__ import annotations

import hashlib
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.exceptions import Conflict, NotFound, ValidationFailure
from apps.core.models import Branch, Company, RoleAssignment
from apps.core.services import audit, rbac
from apps.documents.models import Document, DocumentVersion, RetentionRule

VIEW, UPLOAD, MANAGE, RETENTION = "documents.library.view", "documents.library.upload", "documents.library.manage", "documents.retention.manage"
MAX_BYTES = getattr(settings, "DOCUMENT_MAX_BYTES", 10 * 1024 * 1024)
ALLOWED = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".csv": "text/csv", ".txt": "text/plain",
           ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def _ext(name: str) -> str:
    return ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""


def retention_until_for(company: Company, category: str, today=None):
    rule = RetentionRule.objects.unscoped().filter(company=company, category__iexact=category).first()
    return (today or timezone.localdate()) + timedelta(days=rule.retain_days) if rule else None


def upload(*, actor, company: Company, title: str, category: str, filename: str, content: bytes, branch: Branch | None = None, allowed_role_ids: list[int] | None = None,
           linked_type: str = "", linked_id: str = "", document: Document | None = None, note: str = "") -> Document:
    """A new document, or a new version of ``document``. Nothing is ever overwritten."""
    rbac.require_perm(actor, UPLOAD, company.pk, branch.pk if branch else None)
    ext = _ext(filename or "")
    if ext not in ALLOWED:
        raise ValidationFailure(f"Files of type '{ext or 'none'}' are not accepted. Use: {', '.join(sorted(ALLOWED))}.", code="file_type_refused")
    if not content:
        raise ValidationFailure("The file is empty.", code="file_empty")
    if len(content) > MAX_BYTES:
        raise ValidationFailure(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.", code="file_too_large")
    if not (title or "").strip() or not (category or "").strip():
        raise ValidationFailure("A document needs a title and a category.", code="title_required")
    roles = sorted({int(r) for r in (allowed_role_ids or [])})
    sha = hashlib.sha256(content).hexdigest()
    with transaction.atomic():
        if document is None:
            d = Document.objects.unscoped().create(company=company, branch=branch, title=title.strip()[:200], category=category.strip()[:60], linked_type=linked_type[:40], linked_id=str(linked_id)[:40],
                                                    allowed_role_ids=roles, retention_until=retention_until_for(company, category), created_by=actor)
            n = 1
        else:
            d = Document.objects.unscoped().select_for_update().get(pk=document.pk)
            if d.company_id != company.pk or d.deleted_at:
                raise NotFound("Unknown document.")
            require_visible(actor, d)
            n = d.current_version + 1
            d.current_version = n
            d.save(update_fields=["current_version", "updated_at"])
        DocumentVersion.objects.unscoped().create(document=d, version_no=n, filename=filename[:200], content_type=ALLOWED[ext], size=len(content), sha256=sha, content=content,
                                                   note=note[:300], uploaded_by=actor)
        audit.record(action="documents.uploaded", actor=actor, obj=d, extra={"version": n, "sha256": sha, "filename": filename[:100]})
    return d


def can_see(user, doc: Document) -> bool:
    if doc.deleted_at is not None:
        return False
    if not rbac.has_perm(user, VIEW, doc.company_id, doc.branch_id):  # a branch document needs the permission at that branch
        return False
    if rbac.has_perm(user, MANAGE, doc.company_id, doc.branch_id) or not doc.allowed_role_ids:
        return True
    mine = set(RoleAssignment.objects.unscoped().filter(user_id=user.pk, company_id=doc.company_id).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
               .values_list("role_id", flat=True))
    return bool(mine & set(doc.allowed_role_ids))


def require_visible(user, doc: Document) -> None:
    if not can_see(user, doc):
        raise NotFound("Unknown document.")  # not 403: a document the person may not see should not even be confirmed to exist


def visible_documents(user, company_id: int, *, category: str = "", linked_type: str = "", linked_id: str = "") -> list[Document]:
    rbac.require_company_perm(user, VIEW, company_id)  # a grant at any branch; each document is then checked at its own branch
    qs = Document.objects.unscoped().filter(company_id=company_id, deleted_at__isnull=True).order_by("-updated_at")
    if category:
        qs = qs.filter(category__iexact=category)
    if linked_type:
        qs = qs.filter(linked_type=linked_type, linked_id=str(linked_id))
    return [d for d in qs[:500] if can_see(user, d)]


def get_version(user, doc: Document, version_no: int | None = None) -> DocumentVersion:
    require_visible(user, doc)
    v = DocumentVersion.objects.unscoped().filter(document=doc, version_no=version_no or doc.current_version).first()
    if v is None:
        raise NotFound("Unknown version.")
    audit.record(action="documents.downloaded", actor=user, obj=doc, extra={"version": v.version_no})
    return v


def delete(*, actor, doc: Document) -> Document:
    rbac.require_perm(actor, MANAGE, doc.company_id, doc.branch_id)
    with transaction.atomic():
        d = Document.objects.unscoped().select_for_update().get(pk=doc.pk)
        if d.deleted_at:
            raise Conflict("Already deleted.", code="already_deleted")
        if d.retention_until and timezone.localdate() < d.retention_until:
            raise Conflict(f"This document must be kept until {d.retention_until}.", code="retention_active")
        d.deleted_at, d.deleted_by = timezone.now(), actor
        d.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
        audit.record(action="documents.deleted", actor=actor, obj=d)
    return d


def save_retention_rule(*, actor, company: Company, category: str, retain_days: int) -> RetentionRule:
    """Applies to documents uploaded after the rule is saved; documents already stored keep the date they were given."""
    rbac.require_perm(actor, RETENTION, company.pk)
    if not (category or "").strip() or int(retain_days) < 1:
        raise ValidationFailure("Give a category and a number of days (1 or more).", code="bad_rule")
    try:
        with transaction.atomic():
            r = RetentionRule.objects.unscoped().filter(company=company, category__iexact=category.strip()).first()
            if r is None:
                r = RetentionRule.objects.unscoped().create(company=company, category=category.strip()[:60], retain_days=int(retain_days))
            else:
                r.retain_days = int(retain_days)
                r.save(update_fields=["retain_days", "updated_at"])
            audit.record(action="documents.retention.saved", actor=actor, obj=r, extra={"days": int(retain_days)})
    except IntegrityError:
        raise Conflict("That category already has a rule.", code="duplicate_category") from None
    return r
