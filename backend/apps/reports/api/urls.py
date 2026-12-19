from django.urls import path

from . import builder_views as bv
from . import release_views as rv
from . import views

urlpatterns = [
    path("reports/builder/metrics/", bv.MetricsView.as_view()), path("reports/builder/run/", bv.RunView.as_view()),
    path("reports/builder/definitions/", bv.DefinitionsView.as_view()), path("reports/builder/definitions/<int:pk>/run/", bv.DefinitionRunView.as_view()),
    path("reports/builder/schedules/", bv.SchedulesView.as_view()),
    path("reports/release-check/", rv.ReleaseCheckView.as_view()),
    path("reports/dashboard/", views.DashboardView.as_view()),
    path("reports/sales-summary/", views.SalesSummaryView.as_view()),
    path("reports/top-products/", views.TopProductsView.as_view()),
    path("reports/stock-valuation/", views.StockValuationView.as_view()),
    path("reports/low-stock/", views.LowStockView.as_view()),
    path("reports/purchases/", views.PurchasesView.as_view()),
    path("reports/production/", views.ProductionReportView.as_view()),
    path("reports/payroll-cost/", views.PayrollCostView.as_view()),
]
