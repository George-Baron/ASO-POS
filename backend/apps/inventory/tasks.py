import logging

from celery import shared_task

from apps.core.models import Company
from apps.core.services import audit
from apps.inventory.services import ledger

logger = logging.getLogger(__name__)


@shared_task(name="apps.inventory.tasks.verify_stock_projection")
def verify_stock_projection() -> int:
    """Nightly: compare stock quantities and cost layers with the ledger. Drift is logged as an error and audited."""
    total = 0
    for company in Company.objects.unscoped().filter(is_active=True):
        drift = ledger.verify_projection(company.pk)
        total += len(drift)
        if drift:
            logger.error("stock projection drift in company %s: %d mismatch(es)", company.code, len(drift))
            audit.record(action="inventory.projection_drift", actor=None, obj=company,
                         extra={"mismatches": len(drift), "first": [{k: str(v) for k, v in d.items()} for d in drift[:5]]})
    return total
