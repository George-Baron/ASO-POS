from django.apps import AppConfig


class HrConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.hr"
    label = "hr"

    def ready(self):
        from apps.core import events
        from apps.hr.services import leave

        events.subscribe(events.APPROVAL_APPROVED, lambda p: leave.on_approval(p, "approved"))
        events.subscribe(events.APPROVAL_REJECTED, lambda p: leave.on_approval(p, "rejected"))
        events.subscribe(events.APPROVAL_CANCELLED, lambda p: leave.on_approval(p, "cancelled"))
