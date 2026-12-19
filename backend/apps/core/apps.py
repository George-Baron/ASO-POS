from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    label = "core"

    def ready(self):
        from .services import workflow

        workflow.connect()
        from django.db.models.signals import post_migrate

        from .services import status_triggers

        post_migrate.connect(status_triggers.install, sender=self, dispatch_uid="aso_status_triggers")
