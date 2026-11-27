from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("accounting/accounts", views.AccountViewSet, basename="account")
router.register("accounting/periods", views.FiscalPeriodViewSet, basename="fiscalperiod")
router.register("accounting/bank-statements", views.BankStatementViewSet, basename="bankstatement")
router.register("accounting/journal", views.JournalEntryViewSet, basename="journalentry")

urlpatterns = [path("accounting/trial-balance/", views.TrialBalanceView.as_view())] + router.urls
