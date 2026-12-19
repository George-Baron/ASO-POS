from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.middleware.csrf import get_token
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import PermissionFailure
from apps.core.models import (
    ApprovalPolicy,
    ApprovalRequest,
    AuditEvent,
    Branch,
    Company,
    IncompatibleRolePair,
    Invitation,
    Notification,
    NumberSequence,
    Organisation,
    Role,
    RoleAssignment,
    StockLocation,
    User,
    UserSession,
    Warehouse,
)
from apps.core.permissions_catalogue import PERMISSIONS
from apps.core.services import approvals, audit, crud, invitations, mfa, notifications, rbac
from apps.core.services import auth as auth_service

from . import serializers as s
from .permissions import ActionPermission


# =============================================================================
# Authentication
# =============================================================================
class CsrfView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    mfa_exempt = True

    @extend_schema(responses=inline_serializer("CsrfResponse", {"csrf_token": serializers.CharField()}))
    def get(self, request):
        return Response({"csrf_token": get_token(request)})


class LoginView(APIView):
    """Failed-attempt counters and audit rows persist even when login fails (see services.auth)."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_scope = "login"
    mfa_exempt = True

    @extend_schema(request=s.LoginSerializer, responses={200: OpenApiResponse(description="Logged in; see /auth/me/")})
    def post(self, request):
        SessionAuthentication().enforce_csrf(request)  # login CSRF protection
        ser = s.LoginSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        user = auth_service.login(
            request._request, email=d["email"], password=d["password"],
            otp=d.get("otp", ""), recovery_code=d.get("recovery_code", ""),
        )
        return Response(_me_payload(user))


class LogoutView(APIView):
    mfa_exempt = True

    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        auth_service.logout(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _me_payload(user: User) -> dict:
    companies = Company.objects.for_user(user).order_by("code")
    branches = Branch.objects.for_user(user).order_by("code")
    by_company: dict[int, list] = {}
    for b in branches:
        by_company.setdefault(b.company_id, []).append({"id": b.pk, "code": b.code, "name": b.name})
    return {
        "id": user.pk,
        "email": user.email,
        "full_name": user.full_name,
        "is_platform_admin": user.is_superuser,
        "mfa_enabled": user.mfa_enabled,
        "mfa_enrolment_required": rbac.user_requires_mfa(user) and not user.mfa_enabled,
        "permissions": rbac.permission_summary(user),
        "companies": [
            {"id": c.pk, "code": c.code, "name": c.name, "base_currency": c.base_currency,
             "branches": by_company.get(c.pk, [])}
            for c in companies
        ],
    }


class MeView(APIView):
    mfa_exempt = True

    @extend_schema(responses=inline_serializer("Me", {
        "id": serializers.IntegerField(), "email": serializers.EmailField(),
        "full_name": serializers.CharField(), "is_platform_admin": serializers.BooleanField(),
        "mfa_enabled": serializers.BooleanField(), "mfa_enrolment_required": serializers.BooleanField(),
        "permissions": serializers.ListField(child=serializers.DictField()),
        "companies": serializers.ListField(child=serializers.DictField()),
    }))
    def get(self, request):
        return Response(_me_payload(request.user))


class MfaEnrolView(APIView):
    mfa_exempt = True

    @extend_schema(request=None, responses=inline_serializer(
        "MfaEnrol", {"secret": serializers.CharField(), "otpauth_uri": serializers.CharField()}))
    def post(self, request):
        return Response(mfa.begin_enrolment(user=request.user))


class MfaConfirmView(APIView):
    mfa_exempt = True
    throttle_scope = "sensitive"

    @extend_schema(request=s.MfaCodeSerializer, responses=inline_serializer(
        "MfaRecoveryCodes", {"recovery_codes": serializers.ListField(child=serializers.CharField())}))
    def post(self, request):
        ser = s.MfaCodeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        codes = mfa.confirm_enrolment(user=request.user, code=ser.validated_data["code"])
        return Response({"recovery_codes": codes})


class MfaDisableView(APIView):
    mfa_exempt = True
    throttle_scope = "sensitive"

    @extend_schema(request=s.MfaDisableSerializer, responses={204: None})
    def post(self, request):
        ser = s.MfaDisableSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        mfa.disable(user=request.user, password=ser.validated_data["password"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class PasswordChangeView(APIView):
    mfa_exempt = True
    throttle_scope = "sensitive"

    @extend_schema(request=s.PasswordChangeSerializer, responses={204: None})
    def post(self, request):
        ser = s.PasswordChangeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        auth_service.change_password(
            request._request, user=request.user,
            current=ser.validated_data["current_password"], new=ser.validated_data["new_password"],
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class SessionViewSet(mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """The caller's own login sessions; deleting one revokes it."""

    serializer_class = s.SessionSerializer
    queryset = UserSession.objects.none()  # schema introspection only; real rows come from get_queryset
    mfa_exempt = True

    def get_queryset(self):
        return UserSession.objects.filter(user=self.request.user, revoked_at__isnull=True).order_by("-last_seen_at")

    def perform_destroy(self, instance):
        auth_service.revoke_session(actor=self.request.user, session=instance)


class AcceptInvitationView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_scope = "invite_accept"

    @extend_schema(request=s.AcceptInvitationSerializer, responses={201: s.UserSerializer})
    def post(self, request):
        ser = s.AcceptInvitationSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = invitations.accept(**ser.validated_data)
        return Response(s.UserSerializer(user).data, status=status.HTTP_201_CREATED)


class PermissionCatalogueView(APIView):
    mfa_exempt = True

    @extend_schema(responses=inline_serializer("PermissionCatalogue", {"permissions": serializers.DictField()}))
    def get(self, request):
        return Response({"permissions": PERMISSIONS})


# =============================================================================
# Master data and administration
# =============================================================================
class ScopedViewSet(viewsets.GenericViewSet):
    """Queryset is always narrowed with ``.for_user``; permissions come from ``permission_map``."""

    permission_classes = [ActionPermission]
    model = None
    create_scope_hint = "company"  # which validated field names the company/branch for create checks

    def get_permissions(self):
        from rest_framework.permissions import IsAuthenticated

        from .permissions import MfaEnrolmentComplete

        return [IsAuthenticated(), MfaEnrolmentComplete(), ActionPermission()]

    def get_queryset(self):
        return self.model.objects.for_user(self.request.user).order_by("pk")

    def _scope_for_create(self, data: dict) -> tuple[int | None, int | None]:
        company = data.get("company")
        branch = data.get("branch")
        return (company.pk if company else None), (branch.pk if branch else None)


class MasterDataViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, ScopedViewSet
):
    """Audited create/update. No DELETE: master data is deactivated (``is_active``), never removed."""

    http_method_names = ["get", "post", "patch", "head", "options"]
    platform_admin_create = False

    def perform_create(self, serializer):
        user = self.request.user
        if self.platform_admin_create:
            if not user.is_superuser:
                raise PermissionFailure("Only platform administrators can create this.")
        else:
            company_id, branch_id = self._scope_for_create(serializer.validated_data)
            rbac.require_perm(user, self.permission_map["create"], company_id, branch_id)
        serializer.instance = crud.create_object(model=self.model, data=dict(serializer.validated_data), actor=user)

    def perform_update(self, serializer):
        user = self.request.user
        if self.platform_admin_create and not user.is_superuser:
            raise PermissionFailure("Only platform administrators can change this.")
        serializer.instance = crud.update_object(
            obj=serializer.instance, data=dict(serializer.validated_data), actor=user
        )


class OrganisationViewSet(MasterDataViewSet):
    model = Organisation
    serializer_class = s.OrganisationSerializer
    permission_map = {"list": "core.company.view", "retrieve": "core.company.view",
                      "create": "core.company.manage", "partial_update": "core.company.manage"}
    platform_admin_create = True

    def get_permissions(self):
        perms = super().get_permissions()
        return perms


class CompanyViewSet(MasterDataViewSet):
    model = Company
    serializer_class = s.CompanySerializer
    permission_map = {"list": "core.company.view", "retrieve": "core.company.view",
                      "create": "core.company.manage", "partial_update": "core.company.manage"}
    platform_admin_create = True  # a new company has no scope yet; day-to-day edits use the permission below

    def perform_update(self, serializer):
        user = self.request.user
        company = serializer.instance
        rbac.require_perm(user, "core.company.manage", company.pk)
        serializer.instance = crud.update_object(obj=company, data=dict(serializer.validated_data), actor=user)


class BranchViewSet(MasterDataViewSet):
    model = Branch
    serializer_class = s.BranchSerializer
    permission_map = {"list": "core.branch.view", "retrieve": "core.branch.view",
                      "create": "core.branch.manage", "partial_update": "core.branch.manage"}


class WarehouseViewSet(MasterDataViewSet):
    model = Warehouse
    serializer_class = s.WarehouseSerializer
    permission_map = {"list": "core.warehouse.view", "retrieve": "core.warehouse.view",
                      "create": "core.warehouse.manage", "partial_update": "core.warehouse.manage"}

    def _scope_for_create(self, data):
        branch = data["branch"]
        return branch.company_id, branch.pk


class StockLocationViewSet(MasterDataViewSet):
    model = StockLocation
    serializer_class = s.StockLocationSerializer
    permission_map = {"list": "core.location.view", "retrieve": "core.location.view",
                      "create": "core.location.manage", "partial_update": "core.location.manage"}

    def _scope_for_create(self, data):
        wh = data["warehouse"]
        return wh.company_id, wh.branch_id


class UserViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, ScopedViewSet):
    """Users visible to the caller = themselves plus users with a role in the caller's scope."""

    serializer_class = s.UserSerializer
    http_method_names = ["get", "patch", "head", "options"]
    permission_map = {"list": "core.user.view", "retrieve": "core.user.view", "partial_update": "core.user.manage"}

    def get_queryset(self):
        from django.db.models import Q

        from apps.core.models import compute_scope

        user = self.request.user
        if user.is_superuser:
            return User.objects.order_by("email")
        scope = compute_scope(user)
        q = Q(pk=user.pk)
        if scope.full_companies:
            q |= Q(assignments__company_id__in=scope.full_companies)
        if scope.branches:
            q |= Q(assignments__branch_id__in=scope.branches)
        return User.objects.filter(q).distinct().order_by("email")

    def check_object_permissions(self, request, obj):
        # Users are not company rows: authorise by "holds the permission in a company the target is in".
        perm = self.permission_map[self.action]
        if request.user.is_superuser or (obj.pk == request.user.pk and self.action == "retrieve"):
            return
        target_scopes = RoleAssignment.objects.unscoped().filter(user=obj).values_list("company_id", "branch_id")
        if not any(rbac.has_perm(request.user, perm, c, b) for c, b in target_scopes):
            self.permission_denied(request)

    @transaction.atomic
    def perform_update(self, serializer):
        user = serializer.instance
        before = audit.snapshot(user)
        was_active = user.is_active
        serializer.save()
        if was_active and not user.is_active:
            auth_service.revoke_all_sessions(user=user)
        audit.record(action="user.update", actor=self.request.user, obj=user, before=before,
                     after=audit.snapshot(user), company_id=None)


class RoleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                  mixins.UpdateModelMixin, ScopedViewSet):
    serializer_class = s.RoleSerializer
    queryset = Role.objects.order_by("name")
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {"list": "core.role.view", "retrieve": "core.role.view",
                      "create": "core.role.manage", "partial_update": "core.role.manage"}

    def get_queryset(self):
        return Role.objects.order_by("name")

    def check_object_permissions(self, request, obj):
        pass  # roles are global definitions; edits are platform-admin only inside rbac.save_role

    def perform_create(self, serializer):
        serializer.instance = rbac.save_role(actor=self.request.user, role=None, data=dict(serializer.validated_data))

    def perform_update(self, serializer):
        serializer.instance = rbac.save_role(
            actor=self.request.user, role=serializer.instance, data=dict(serializer.validated_data)
        )


class RoleAssignmentViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, ScopedViewSet):
    model = RoleAssignment
    serializer_class = s.RoleAssignmentSerializer
    permission_map = {"list": "core.assignment.view", "create": "core.assignment.manage",
                      "destroy": "core.assignment.manage"}

    def get_queryset(self):
        return RoleAssignment.objects.for_user(self.request.user).select_related("role")

    def perform_create(self, serializer):
        d = serializer.validated_data
        serializer.instance = rbac.assign_role(
            actor=self.request.user, user=d["user"], role=d["role"], company=d["company"], branch=d.get("branch"),
            expires_at=d.get("expires_at"), reason=d.get("reason", ""),
        )

    def perform_destroy(self, instance):
        rbac.revoke_assignment(actor=self.request.user, assignment=instance)


class IncompatibleRolePairViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin,
                                  ScopedViewSet):
    serializer_class = s.IncompatibleRolePairSerializer
    permission_map = {"list": "core.role.view", "create": "core.role.manage", "destroy": "core.role.manage"}

    def get_queryset(self):
        return IncompatibleRolePair.objects.all()

    def check_object_permissions(self, request, obj):
        pass

    def get_serializer_class(self):
        return s.IncompatiblePairCreateSerializer if self.action == "create" else s.IncompatibleRolePairSerializer

    @extend_schema(request=s.IncompatiblePairCreateSerializer, responses={201: s.IncompatibleRolePairSerializer})
    def create(self, request, *args, **kwargs):
        ser = s.IncompatiblePairCreateSerializer(data=request.data, context=self.get_serializer_context())
        ser.is_valid(raise_exception=True)
        pair = rbac.add_incompatible_pair(actor=request.user, **ser.validated_data)
        return Response(s.IncompatibleRolePairSerializer(pair).data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def perform_destroy(self, instance):
        if not self.request.user.is_superuser:
            raise PermissionFailure("Only platform administrators may remove incompatible-role rules.")
        before = audit.snapshot(instance)
        instance.delete()
        audit.record(action="incompatiblerolepair.delete", actor=self.request.user,
                     object_type="core.incompatiblerolepair", object_id=str(before["id"]), before=before)


class InvitationViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, ScopedViewSet):
    serializer_class = s.InvitationSerializer
    queryset = Invitation.objects.none()  # schema introspection only
    permission_map = {"list": "core.user.invite", "create": "core.user.invite", "revoke": "core.user.invite"}

    def get_queryset(self):
        qs = Invitation.objects.order_by("-id")
        if self.request.user.is_superuser:
            return qs
        return qs.filter(invited_by=self.request.user)

    def check_object_permissions(self, request, obj):
        pass

    @extend_schema(request=s.InvitationCreateSerializer, responses={201: s.InvitationSerializer})
    def create(self, request, *args, **kwargs):
        ser = s.InvitationCreateSerializer(data=request.data, context=self.get_serializer_context())
        ser.is_valid(raise_exception=True)
        inv, token = invitations.invite(
            actor=request.user, email=ser.validated_data["email"], assignments=ser.validated_data["assignments"]
        )
        body = dict(s.InvitationSerializer(inv).data)
        if not settings.IS_PROD:  # local use: email goes to the console, so show the link here. Never in staging/prod.
            body["accept_link"] = f"{settings.FRONTEND_URL}/accept-invite?token={token}"
        return Response(body, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        invitations.revoke(actor=request.user, invitation=self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)


# =============================================================================
# Approvals
# =============================================================================
class ApprovalPolicyViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                            mixins.UpdateModelMixin, ScopedViewSet):
    model = ApprovalPolicy
    serializer_class = s.ApprovalPolicySerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_map = {"list": "core.approvalpolicy.view", "retrieve": "core.approvalpolicy.view",
                      "create": "core.approvalpolicy.manage", "partial_update": "core.approvalpolicy.manage"}

    def get_queryset(self):
        return ApprovalPolicy.objects.for_user(self.request.user).prefetch_related("steps")

    def perform_create(self, serializer):
        d = dict(serializer.validated_data)
        steps = d.pop("steps")
        serializer.instance = approvals.save_policy(actor=self.request.user, policy=None, data=d, steps=steps)

    def perform_update(self, serializer):
        d = dict(serializer.validated_data)
        steps = d.pop("steps", None)
        serializer.instance = approvals.save_policy(
            actor=self.request.user, policy=serializer.instance, data=d, steps=steps
        )


class ApprovalRequestViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                             ScopedViewSet):
    model = ApprovalRequest
    serializer_class = s.ApprovalRequestSerializer
    filterset_fields = ["status", "doc_type"]
    permission_map = {"list": "core.approval.view", "retrieve": "core.approval.view",
                      "create": "core.approval.create", "approve": "core.approval.decide",
                      "reject": "core.approval.decide", "cancel": "core.approval.view"}

    def get_queryset(self):
        qs = ApprovalRequest.objects.for_user(self.request.user).prefetch_related("decisions__decided_by")
        status_ = self.request.query_params.get("status")
        return qs.filter(status=status_) if status_ else qs

    @extend_schema(request=s.SubmitApprovalSerializer, responses={201: s.ApprovalRequestSerializer})
    def create(self, request, *args, **kwargs):
        ser = s.SubmitApprovalSerializer(data=request.data, context=self.get_serializer_context())
        ser.is_valid(raise_exception=True)
        req = approvals.submit(actor=request.user, **ser.validated_data)
        return Response(s.ApprovalRequestSerializer(req).data, status=status.HTTP_201_CREATED)

    def _decide(self, request, pk, decision):
        obj = self.get_object()  # scope + object-level permission
        ser = s.DecideSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        req = approvals.decide(actor=request.user, request_id=obj.pk, decision=decision,
                               comment=ser.validated_data.get("comment", ""))
        return Response(s.ApprovalRequestSerializer(req).data)

    @extend_schema(request=s.DecideSerializer, responses=s.ApprovalRequestSerializer)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return self._decide(request, pk, "approve")

    @extend_schema(request=s.DecideSerializer, responses=s.ApprovalRequestSerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        return self._decide(request, pk, "reject")

    @extend_schema(request=None, responses=s.ApprovalRequestSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        obj = self.get_object()
        return Response(s.ApprovalRequestSerializer(approvals.cancel(actor=request.user, request_id=obj.pk)).data)


# =============================================================================
# Read-only platform data
# =============================================================================
class AuditEventViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, ScopedViewSet):
    model = AuditEvent
    serializer_class = s.AuditEventSerializer
    permission_map = {"list": "core.audit.view", "retrieve": "core.audit.view"}

    def get_queryset(self):
        qs = AuditEvent.objects.for_user(self.request.user)
        p = self.request.query_params
        for param, field in (("action", "action"), ("object_type", "object_type"), ("object_id", "object_id"),
                             ("actor_id", "actor_id")):
            if p.get(param):
                qs = qs.filter(**{field: p[param]})
        return qs


class NumberSequenceViewSet(mixins.ListModelMixin, ScopedViewSet):
    model = NumberSequence
    serializer_class = s.NumberSequenceSerializer
    permission_map = {"list": "core.numbering.view"}


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """The caller's own notifications only."""

    serializer_class = s.NotificationSerializer
    queryset = Notification.objects.none()  # schema introspection only
    mfa_exempt = False

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user)

    @extend_schema(responses=inline_serializer("UnreadCount", {"unread": serializers.IntegerField()}))
    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        return Response({"unread": self.get_queryset().filter(read_at__isnull=True).count()})

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        notifications.mark_read(user=request.user, notification_id=int(pk))
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=None, responses={204: None})
    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request):
        notifications.mark_all_read(user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
