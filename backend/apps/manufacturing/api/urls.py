from django.urls import path
from rest_framework.routers import DefaultRouter

from . import routing_views as rv
from . import views

router = DefaultRouter()
router.register("manufacturing/boms", views.BomViewSet, basename="bom")
router.register("manufacturing/orders", views.ProductionOrderViewSet, basename="production-order")

urlpatterns = [path("manufacturing/accounts/", views.AccountsView.as_view()),
               path("manufacturing/work-centres/", rv.WorkCentresView.as_view()), path("manufacturing/work-centres/<int:pk>/", rv.WorkCentreDetailView.as_view()),
               path("manufacturing/boms/<int:pk>/revise/", rv.ReviseView.as_view()), path("manufacturing/boms/<int:pk>/route/", rv.RouteView.as_view()),
               path("manufacturing/boms/<int:pk>/costing/", rv.CostingView.as_view()), *router.urls]
