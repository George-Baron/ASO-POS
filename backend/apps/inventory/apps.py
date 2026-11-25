from django.apps import AppConfig


class InventoryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.inventory"
    label = "inventory"

    def ready(self):
        from apps.core.services import workflow
        from apps.inventory.models import PriceList, StockAdjustment

        if StockAdjustment.WORKFLOW_TYPE not in workflow._registry:
            workflow.register(StockAdjustment.WORKFLOW_TYPE, model=StockAdjustment)
        if PriceList.WORKFLOW_TYPE not in workflow._registry:
            workflow.register(PriceList.WORKFLOW_TYPE, model=PriceList)
