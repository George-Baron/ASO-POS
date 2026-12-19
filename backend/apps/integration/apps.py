from django.apps import AppConfig


class IntegrationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.integration"
    label = "integration"

    def ready(self):
        from apps.integration.services import hooks

        hooks.register()
