from django.urls import path
from rest_framework.routers import DefaultRouter

from . import pick_views, quote_views, receivable_views, store_views, views

router = DefaultRouter()
router.register("sales/terminals", views.TerminalViewSet, basename="terminal")
router.register("sales/sales", views.SaleViewSet, basename="sale")
router.register("sales/rejected", views.RejectedSaleViewSet, basename="rejected")
router.register("sales/returns", views.ReturnViewSet, basename="return")
router.register("sales/shifts", views.ShiftViewSet, basename="shift")
router.register("sales/quotations", quote_views.QuotationViewSet, basename="quotation")
router.register("sales/orders", quote_views.SalesOrderViewSet, basename="salesorder")
router.register("sales/invoices", receivable_views.InvoiceViewSet, basename="salesinvoice")
router.register("sales/customer-receipts", receivable_views.ReceiptViewSet, basename="customerreceipt")
router.register("sales/pick-lists", pick_views.PickListViewSet, basename="picklist")
router.register("sales/web-orders", store_views.WebOrderViewSet, basename="weborder")
router.register("sales/devices", views.DeviceViewSet, basename="device")

urlpatterns = [path("store/paystack-webhook/", store_views.PaystackWebhookView.as_view()),
    path("store/<str:company_code>/products/", store_views.StoreProductsView.as_view()),
    path("store/<str:company_code>/checkout/", store_views.StoreCheckoutView.as_view()),
    path("store/<str:company_code>/orders/<str:ref>/", store_views.StoreOrderView.as_view()),
    path("sales/store-settings/", store_views.StoreSettingsView.as_view()),
    path("sales/receivable-account/", receivable_views.ReceivableAccountView.as_view()),
    path("devices/sync/customers/", views.DeviceSyncCustomersView.as_view()),
    path("sales/settings/", views.SalesSettingsView.as_view()),
                path("sales/posting-accounts/", views.PostingAccountsView.as_view()),
                path("devices/me/", views.DeviceSelfView.as_view()),
                path("sales/cashiers/", views.CashierPinView.as_view()),
                path("sales/cashiers/set-pin/", views.CashierSetPinView.as_view()),
                path("sales/cashiers/remove-pin/", views.CashierRemovePinView.as_view()),
                path("devices/sync/cashiers/", views.DeviceSyncCashiersView.as_view()),
                path("devices/sync/cashier-login/", views.DeviceCashierLoginView.as_view()),
                path("devices/sync/sales/", views.DeviceSyncSalesView.as_view()),
                path("devices/sync/void/", views.DeviceVoidSaleView.as_view()),
                path("devices/sync/shifts/", views.DeviceSyncShiftsView.as_view()),
                path("devices/sync/catalog/", views.DeviceSyncCatalogView.as_view())] + router.urls
