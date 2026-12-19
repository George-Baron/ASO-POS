from django.urls import path
from rest_framework.routers import DefaultRouter

from . import admin_views as av
from . import views
from . import workflow_views as wv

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
    path("branches/<int:pk>/close/", av.BranchCloseView.as_view()),
    path("branches/<int:pk>/reopen/", av.BranchReopenView.as_view()),
    path("users/<int:pk>/unlock/", av.UserUnlockView.as_view()),
    path("users/<int:pk>/sign-out/", av.UserSignOutView.as_view()),
    path("role-assignments/delegate/", av.DelegateView.as_view()),
    path("access-review/", av.AccessReviewView.as_view()),
    path("roles/<int:pk>/history/", av.RoleHistoryView.as_view()),
    path("approvals-centre/", wv.CentreView.as_view()),
    path("approval-delegations/", wv.DelegationsView.as_view()),
    path("approval-delegations/<int:pk>/revoke/", wv.DelegationRevokeView.as_view()),
    path("workflow/history/", wv.HistoryView.as_view()),
    path("workflow/reopen/", wv.ReopenView.as_view()),
    path("backups/", av.BackupsView.as_view()),
    path("backups/<int:pk>/test-restore/", av.BackupTestView.as_view()),
    path("restore-requests/", av.RestoreRequestsView.as_view()),
    path("restore-requests/<int:pk>/decide/", av.RestoreDecisionView.as_view()),
    path("system/status/", av.SystemStatusView.as_view()),
    path("meta/permissions/", views.PermissionCatalogueView.as_view()),
] + router.urls
