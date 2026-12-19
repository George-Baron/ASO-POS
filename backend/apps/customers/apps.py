from django.apps import AppConfig


class CustomersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.customers"
    label = "customers"

    def ready(self) -> None:
        from apps.core import events
        from apps.customers.services import loyalty_rule

        events.subscribe(loyalty_rule.SALE_RECORDED, loyalty_rule.on_sale_recorded)
        events.subscribe(loyalty_rule.SALE_VOIDED, loyalty_rule.on_sale_voided)
        events.subscribe(loyalty_rule.POINTS_REDEEMED, loyalty_rule.on_points_redeemed)
