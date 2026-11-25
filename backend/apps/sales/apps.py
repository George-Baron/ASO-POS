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
