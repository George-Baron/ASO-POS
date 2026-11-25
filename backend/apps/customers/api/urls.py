from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("customers/customers", views.CustomerViewSet, basename="customer")

urlpatterns = [path("customers/loyalty-rule/", views.LoyaltyRuleView.as_view()), *router.urls]
