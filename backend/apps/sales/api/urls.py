from django.urls import path
from rest_framework.routers import DefaultRouter

from . import pick_views, quote_views, receivable_views, store_views, views
from . import step7_views as s7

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

urlpatterns = [
    path("sales/recalls/<int:pk>/trace/", views.RecallTraceSalesView.as_view()),path("store/paystack-webhook/", store_views.PaystackWebhookView.as_view()),
    path("store/<str:company_code>/products/", store_views.StoreProductsView.as_view()),
    path("store/<str:company_code>/checkout/", store_views.StoreCheckoutView.as_view()),
    path("store/<str:company_code>/orders/<str:ref>/", store_views.StoreOrderView.as_view()),
    path("sales/store-settings/", store_views.StoreSettingsView.as_view()),
    path("sales/credit-terms/", s7.CreditTermsView.as_view()),
    path("sales/credit-terms/<str:action>/", s7.CreditHoldView.as_view()),
    path("sales/delivery-zones/", s7.DeliveryZonesView.as_view()),
    path("sales/delivery-zones/<int:pk>/", s7.DeliveryZoneView.as_view()),
    path("sales/reps/", s7.RepsView.as_view()),
    path("sales/commission-accounts/", s7.CommissionAccountsView.as_view()),
    path("sales/commission-runs/", s7.CommissionRunsView.as_view()),
    path("sales/commission-runs/<int:pk>/<str:action>/", s7.CommissionRunActionView.as_view()),
    path("sales/leads/", s7.LeadsView.as_view()),
    path("sales/leads/<int:pk>/<str:action>/", s7.LeadActionView.as_view()),
    path("sales/opportunities/", s7.OpportunitiesView.as_view()),
    path("sales/opportunities/<int:pk>/<str:action>/", s7.OpportunityActionView.as_view()),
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
                path("devices/sync/till-events/", views.DeviceSyncTillEventsView.as_view()),
                path("sales/void-report/", views.VoidReportView.as_view()),
                path("sales/till-rules/", views.TillRulesView.as_view()),
                path("devices/sync/catalog/", views.DeviceSyncCatalogView.as_view())] + router.urls
