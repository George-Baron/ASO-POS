from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("manufacturing/boms", views.BomViewSet, basename="bom")
router.register("manufacturing/orders", views.ProductionOrderViewSet, basename="production-order")

urlpatterns = [path("manufacturing/accounts/", views.AccountsView.as_view()), *router.urls]
