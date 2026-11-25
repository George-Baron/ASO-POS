from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("organisations", views.OrganisationViewSet, basename="organisation")
router.register("companies", views.CompanyViewSet, basename="company")
router.register("branches", views.BranchViewSet, basename="branch")
router.register("warehouses", views.WarehouseViewSet, basename="warehouse")
router.register("locations", views.StockLocationViewSet, basename="location")
router.register("users", views.UserViewSet, basename="user")
router.register("roles", views.RoleViewSet, basename="role")
router.register("role-assignments", views.RoleAssignmentViewSet, basename="roleassignment")
router.register("incompatible-roles", views.IncompatibleRolePairViewSet, basename="incompatiblerolepair")
router.register("invitations", views.InvitationViewSet, basename="invitation")
router.register("approval-policies", views.ApprovalPolicyViewSet, basename="approvalpolicy")
router.register("approvals", views.ApprovalRequestViewSet, basename="approvalrequest")
router.register("audit-events", views.AuditEventViewSet, basename="auditevent")
router.register("number-sequences", views.NumberSequenceViewSet, basename="numbersequence")
router.register("notifications", views.NotificationViewSet, basename="notification")
router.register("auth/sessions", views.SessionViewSet, basename="session")

urlpatterns = [
    path("auth/csrf/", views.CsrfView.as_view()),
    path("auth/login/", views.LoginView.as_view()),
    path("auth/logout/", views.LogoutView.as_view()),
    path("auth/me/", views.MeView.as_view()),
    path("auth/password/", views.PasswordChangeView.as_view()),
    path("auth/mfa/enrol/", views.MfaEnrolView.as_view()),
    path("auth/mfa/confirm/", views.MfaConfirmView.as_view()),
    path("auth/mfa/disable/", views.MfaDisableView.as_view()),
    path("auth/accept-invitation/", views.AcceptInvitationView.as_view()),
    path("meta/permissions/", views.PermissionCatalogueView.as_view()),
] + router.urls
