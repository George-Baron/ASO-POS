from django.urls import path
from rest_framework.routers import DefaultRouter

from . import landed_views, views

router = DefaultRouter()
router.register("purchasing/suppliers", views.SupplierViewSet, basename="supplier")
router.register("purchasing/orders", views.OrderViewSet, basename="purchase-order")
router.register("purchasing/receipts", views.ReceiptViewSet, basename="goods-receipt")
router.register("purchasing/bills", views.BillViewSet, basename="supplier-bill")
router.register("purchasing/payments", views.PaymentViewSet, basename="supplier-payment")
router.register("purchasing/landed-costs", landed_views.LandedCostViewSet, basename="landed-cost")

urlpatterns = [path("purchasing/accounts/", views.PurchasingAccountsView.as_view()), *router.urls]
