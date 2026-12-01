from django.urls import path

from . import views

urlpatterns = [
    path("reports/dashboard/", views.DashboardView.as_view()),
    path("reports/sales-summary/", views.SalesSummaryView.as_view()),
    path("reports/top-products/", views.TopProductsView.as_view()),
    path("reports/stock-valuation/", views.StockValuationView.as_view()),
    path("reports/low-stock/", views.LowStockView.as_view()),
    path("reports/purchases/", views.PurchasesView.as_view()),
    path("reports/production/", views.ProductionReportView.as_view()),
    path("reports/payroll-cost/", views.PayrollCostView.as_view()),
]
