from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("purchasing/suppliers", views.SupplierViewSet, basename="supplier")
router.register("purchasing/orders", views.OrderViewSet, basename="purchase-order")
router.register("purchasing/receipts", views.ReceiptViewSet, basename="goods-receipt")

urlpatterns = [path("purchasing/accounts/", views.PurchasingAccountsView.as_view()), *router.urls]
