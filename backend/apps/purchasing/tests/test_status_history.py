"""Step 6: plain-status documents also leave a status history row."""

import pytest
from django.db import connection

from apps.core.models import StatusHistory

pytestmark = pytest.mark.django_db


def test_raw_sql_status_change_on_a_plain_document_still_leaves_a_history_row(company, branch_a, admin_user):
    from apps.purchasing.models import Requisition
    r = Requisition.objects.unscoped().create(company=company, branch=branch_a, created_by=admin_user, reference="REQ-RAW", client_key="k-raw", status="open")
    with connection.cursor() as c:
        c.execute("update purchasing_requisition set status='cancelled' where id=%s", [r.pk])
    h = StatusHistory.objects.unscoped().get(doc_type="purchasing.requisition", doc_id=str(r.pk))
    assert (h.from_status, h.to_status, h.actor_id) == ("open", "cancelled", None)  # no actor was supplied, and the row says so


def test_service_status_change_on_a_plain_document_records_who_and_why(admin_user, company, branch_a):
    from apps.purchasing.models import Requisition
    from apps.purchasing.services import requisitions
    r = Requisition.objects.unscoped().create(company=company, branch=branch_a, created_by=admin_user, reference="REQ-1", client_key="k1", status="open")
    requisitions.cancel(actor=admin_user, requisition=r, reason="not needed")
    h = StatusHistory.objects.unscoped().get(doc_type="purchasing.requisition", doc_id=str(r.pk))
    assert h.actor_id == admin_user.pk and h.reason == "not needed" and (h.from_status, h.to_status) == ("open", "cancelled")
