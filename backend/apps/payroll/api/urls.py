from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("payroll/employees", views.EmployeeViewSet, basename="employee")
router.register("payroll/rule-sets", views.RuleSetViewSet, basename="payroll-rule-set")
router.register("payroll/runs", views.PayRunViewSet, basename="pay-run")

urlpatterns = [path("payroll/accounts/", views.PayrollAccountsView.as_view()), *router.urls]
