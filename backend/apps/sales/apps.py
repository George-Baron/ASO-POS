from django.apps import AppConfig


class SalesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.sales"
    label = "sales"

    def ready(self):
        from apps.core.services import workflow
        from apps.sales.models import SaleReturn

        if SaleReturn.WORKFLOW_TYPE not in workflow._registry:
            workflow.register(SaleReturn.WORKFLOW_TYPE, model=SaleReturn)

        from apps.core import events
        from apps.sales.services import commission, quotes

        events.subscribe(events.APPROVAL_APPROVED, lambda p: quotes.on_approval(p, True))
        events.subscribe(events.APPROVAL_REJECTED, lambda p: quotes.on_approval(p, False))
        events.subscribe(events.APPROVAL_CANCELLED, lambda p: quotes.on_approval(p, False))
        events.subscribe(events.APPROVAL_APPROVED, lambda p: commission.on_approval(p, "approved"))
        events.subscribe(events.APPROVAL_REJECTED, lambda p: commission.on_approval(p, "rejected"))
        events.subscribe(events.APPROVAL_CANCELLED, lambda p: commission.on_approval(p, "rejected"))
