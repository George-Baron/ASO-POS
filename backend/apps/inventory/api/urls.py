from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.inventory.pricing.api import views as pricing_views

from . import views

router = DefaultRouter()
router.register("stock/on-hand", views.StockOnHandViewSet, basename="stock-on-hand")
router.register("stock/moves", views.StockMoveViewSet, basename="stock-move")
router.register("inventory/adjustments", views.AdjustmentViewSet, basename="stock-adjustment")

router.register("pricing/levels", pricing_views.PriceLevelViewSet, basename="price-level")
router.register("pricing/lists", pricing_views.PriceListViewSet, basename="price-list")
router.register("pricing/history", pricing_views.PriceHistoryViewSet, basename="price-history")

urlpatterns = [
    path("inventory/accounts/", views.InventoryAccountsView.as_view()),
    path("stock/valuation/", views.ValuationView.as_view()),
    path("pricing/resolve/", pricing_views.ResolveView.as_view()),
    path("pricing/settings/", pricing_views.SettingsView.as_view()),
] + router.urls
