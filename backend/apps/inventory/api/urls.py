from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.inventory.pricing.api import views as pricing_views

from . import availability_views as av
from . import putaway_views as pw
from . import reorder_views as ro
from . import views
from . import warehouse_views as wh

router = DefaultRouter()
router.register("stock/on-hand", views.StockOnHandViewSet, basename="stock-on-hand")
router.register("stock/moves", views.StockMoveViewSet, basename="stock-move")
router.register("inventory/adjustments", views.AdjustmentViewSet, basename="stock-adjustment")
router.register("inventory/transfers", wh.TransferViewSet, basename="stock-transfer")
router.register("inventory/branch-transfers", wh.BranchTransferViewSet, basename="branch-transfer")
router.register("inventory/putaway-rules", pw.PutawayRuleViewSet, basename="putaway-rule")
router.register("inventory/reorder-levels", ro.ReorderLevelViewSet, basename="reorder-level")
router.register("inventory/counts", wh.CycleCountViewSet, basename="cycle-count")

router.register("pricing/levels", pricing_views.PriceLevelViewSet, basename="price-level")
router.register("pricing/lists", pricing_views.PriceListViewSet, basename="price-list")
router.register("pricing/history", pricing_views.PriceHistoryViewSet, basename="price-history")

urlpatterns = [
    path("inventory/finder/", av.FinderView.as_view()),
    path("inventory/availability/", av.AvailabilityView.as_view()),
    path("inventory/reservations/", av.ReserveView.as_view()),
    path("inventory/reservations/release/", av.ReleaseReservationView.as_view()),
    path("inventory/allocations/", av.AllocateView.as_view()),
    path("inventory/holds/", av.HoldsView.as_view()),
    path("inventory/holds/release/", av.HoldReleaseView.as_view()),
    path("inventory/hold-limit/", av.HoldLimitView.as_view()),
    path("inventory/recalls/", av.RecallsView.as_view()),
    path("inventory/recalls/<int:pk>/trace/", av.RecallTraceView.as_view()),
    path("inventory/recalls/<int:pk>/close/", av.RecallCloseView.as_view()),
    path("inventory/replenishment/", av.ReplenishmentView.as_view()),
    path("inventory/putaway-suggest/", pw.PutawaySuggestView.as_view()),
    path("inventory/accounts/", views.InventoryAccountsView.as_view()),
    path("stock/valuation/", views.ValuationView.as_view()),
    path("pricing/resolve/", pricing_views.ResolveView.as_view()),
    path("pricing/settings/", pricing_views.SettingsView.as_view()),
] + router.urls
