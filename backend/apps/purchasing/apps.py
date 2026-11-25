from django.apps import AppConfig


class PurchasingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.purchasing"
    label = "purchasing"

    def ready(self):
        from apps.core.services import workflow
        from apps.purchasing.models import PurchaseOrder

        if PurchaseOrder.WORKFLOW_TYPE not in workflow._registry:
            workflow.register(PurchaseOrder.WORKFLOW_TYPE, model=PurchaseOrder)
