from django.apps import AppConfig


class AccountingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounting"
    label = "accounting"

    def ready(self):
        from apps.accounting.services import expenses, periods
        from apps.core import events

        events.subscribe(events.APPROVAL_APPROVED, lambda p: expenses.on_approval(p, "approved"))
        events.subscribe(events.APPROVAL_REJECTED, lambda p: expenses.on_approval(p, "rejected"))
        events.subscribe(events.APPROVAL_CANCELLED, lambda p: expenses.on_approval(p, "rejected"))
        events.subscribe(events.APPROVAL_APPROVED, lambda p: periods.on_reopen_approval(p, "approved"))
        events.subscribe(events.APPROVAL_REJECTED, lambda p: periods.on_reopen_approval(p, "rejected"))
        events.subscribe(events.APPROVAL_CANCELLED, lambda p: periods.on_reopen_approval(p, "rejected"))
