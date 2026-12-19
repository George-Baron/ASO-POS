from django.urls import path
from rest_framework.routers import DefaultRouter

from . import finance_views as fv
from . import views

router = DefaultRouter()
router.register("accounting/accounts", views.AccountViewSet, basename="account")
router.register("accounting/periods", views.FiscalPeriodViewSet, basename="fiscalperiod")
router.register("accounting/bank-statements", views.BankStatementViewSet, basename="bankstatement")
router.register("accounting/journal", views.JournalEntryViewSet, basename="journalentry")

urlpatterns = [path("accounting/tax-rules/", fv.TaxRulesView.as_view()), path("accounting/tax-rules/<int:pk>/review/", fv.TaxRuleReviewView.as_view()),
               path("accounting/expenses/", fv.ExpensesView.as_view()), path("accounting/expenses/<int:pk>/<str:action>/", fv.ExpenseActionView.as_view()),
               path("accounting/petty-funds/", fv.PettyFundsView.as_view()), path("accounting/petty-funds/<int:pk>/replenish/", fv.PettyReplenishView.as_view()),
               path("accounting/assets/", fv.AssetsView.as_view()), path("accounting/assets/<int:pk>/<str:action>/", fv.AssetActionView.as_view()),
               path("accounting/depreciation/", fv.DepreciationView.as_view()),
               path("accounting/budgets/", fv.BudgetsView.as_view()), path("accounting/budgets/<int:pk>/", fv.BudgetDetailView.as_view()),
               path("accounting/manual-journal/", fv.ManualJournalView.as_view()), path("accounting/chart-review/", fv.ChartReviewView.as_view()),
               path("accounting/trial-balance/", views.TrialBalanceView.as_view()),
               path("accounting/statements/income/", views.IncomeStatementView.as_view()),
               path("accounting/statements/balance-sheet/", views.BalanceSheetView.as_view()),
               path("accounting/year-end-close/", views.YearEndCloseView.as_view())] + router.urls
