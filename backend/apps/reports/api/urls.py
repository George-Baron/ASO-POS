from django.urls import path

from . import views

urlpatterns = [
    path("reports/dashboard/", views.DashboardView.as_view()),
    path("reports/sales-summary/", views.SalesSummaryView.as_view()),
    path("reports/top-products/", views.TopProductsView.as_view()),
    path("reports/stock-valuation/", views.StockValuationView.as_view()),
]
