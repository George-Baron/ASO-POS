"""Administration endpoints: closing branches, unlock, temporary access, access review, backups."""

from __future__ import annotations

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.exceptions import ValidationFailure
from apps.core.models import BackupRun, Branch, Company, RestoreRequest, Role, User
from apps.core.services import admin_ops, backups, rbac


def _branch(request, pk):
    b = Branch.objects.for_user(request.user).filter(pk=pk).first()
    if b is None:
        raise ValidationFailure("Unknown branch.", code="unknown_scope")
    return b


class ReasonIn(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class BranchCloseView(APIView):
    @extend_schema(request=ReasonIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        d = ReasonIn(data=request.data)
        d.is_valid(raise_exception=True)
        b = admin_ops.close_branch(actor=request.user, branch=_branch(request, pk), reason=d.validated_data["reason"])
        return Response({"id": b.pk, "is_active": b.is_active, "closed_at": b.closed_at, "closed_reason": b.closed_reason})


class BranchReopenView(APIView):
    @extend_schema(request=ReasonIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        d = ReasonIn(data=request.data)
        d.is_valid(raise_exception=True)
        b = admin_ops.reopen_branch(actor=request.user, branch=_branch(request, pk), reason=d.validated_data["reason"])
        return Response({"id": b.pk, "is_active": b.is_active})


def _user(pk):
    u = User.objects.filter(pk=pk).first()
    if u is None:
        raise ValidationFailure("Unknown user.", code="unknown_user")
    return u


class UserUnlockView(APIView):
    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        u = admin_ops.unlock_user(actor=request.user, target=_user(pk))
        return Response({"id": u.pk, "locked": False})


class UserSignOutView(APIView):
    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        return Response({"signed_out": admin_ops.sign_out_everywhere(actor=request.user, target=_user(pk))})


class DelegateIn(serializers.Serializer):
    user = serializers.IntegerField()
    role = serializers.IntegerField()
    company = serializers.IntegerField()
    branch = serializers.IntegerField(required=False, allow_null=True, default=None)
    expires_at = serializers.DateTimeField()
    reason = serializers.CharField(max_length=300)


class DelegateView(APIView):
    @extend_schema(request=DelegateIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        d = DelegateIn(data=request.data)
        d.is_valid(raise_exception=True)
        v = d.validated_data
        company = Company.objects.for_user(request.user).filter(pk=v["company"]).first()
        branch = Branch.objects.for_user(request.user).filter(pk=v["branch"], company_id=v["company"]).first() if v["branch"] else None
        role, user = Role.objects.filter(pk=v["role"]).first(), User.objects.filter(pk=v["user"]).first()
        if not (company and role and user) or (v["branch"] and branch is None):
            raise ValidationFailure("Unknown user, role, company or branch.", code="unknown_scope")
        a = rbac.delegate_role(actor=request.user, user=user, role=role, company=company, branch=branch, expires_at=v["expires_at"], reason=v["reason"])
        return Response({"id": a.pk, "expires_at": a.expires_at}, status=status.HTTP_201_CREATED)


class AccessReviewView(APIView):
    @extend_schema(parameters=[OpenApiParameter("company", OpenApiTypes.INT, required=True)], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        try:
            cid = int(request.query_params["company"])
        except (KeyError, ValueError):
            raise ValidationFailure("company is required.", code="bad_parameter") from None
        return Response({"results": admin_ops.access_review(actor=request.user, company_id=cid)})


class RoleHistoryView(APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, pk: int):
        return Response({"results": admin_ops.role_history(actor=request.user, role_id=pk)})


def _backup(b: BackupRun) -> dict:
    return {"id": b.pk, "file_name": b.file_name, "size_bytes": b.size_bytes, "status": b.status, "error": b.error, "scheduled": b.scheduled,
            "created_at": b.created_at, "tested": b.tested_at is not None, "tested_at": b.tested_at, "test_ok": b.test_ok, "test_result": b.test_result}


def _restore(r: RestoreRequest) -> dict:
    return {"id": r.pk, "backup": r.backup_id, "file_name": r.backup.file_name, "reason": r.reason, "status": r.status, "requested_by": r.requested_by.email,
            "decided_by": r.decided_by.email if r.decided_by else None, "decision_note": r.decision_note, "created_at": r.created_at}


class BackupsView(APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        rbac.require_perm(request.user, "core.backup.view")
        return Response({"results": [_backup(b) for b in BackupRun.objects.all()[:100]]})

    @extend_schema(request=None, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        return Response(_backup(backups.run_backup(actor=request.user)), status=status.HTTP_201_CREATED)


class BackupTestView(APIView):
    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        b = BackupRun.objects.filter(pk=pk).first()
        if b is None:
            raise ValidationFailure("Unknown backup.", code="unknown_backup")
        return Response(_backup(backups.verify_restore(actor=request.user, backup=b)))


class RestoreIn(serializers.Serializer):
    backup = serializers.IntegerField()
    reason = serializers.CharField(max_length=500)


class DecideIn(serializers.Serializer):
    approve = serializers.BooleanField()
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class RestoreRequestsView(APIView):
    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        rbac.require_perm(request.user, "core.backup.view")
        return Response({"results": [_restore(r) for r in RestoreRequest.objects.select_related("backup", "requested_by", "decided_by")[:100]]})

    @extend_schema(request=RestoreIn, responses={201: OpenApiTypes.OBJECT})
    def post(self, request):
        d = RestoreIn(data=request.data)
        d.is_valid(raise_exception=True)
        b = BackupRun.objects.filter(pk=d.validated_data["backup"]).first()
        if b is None:
            raise ValidationFailure("Unknown backup.", code="unknown_backup")
        r = backups.request_restore(actor=request.user, backup=b, reason=d.validated_data["reason"])
        return Response(_restore(r), status=status.HTTP_201_CREATED)


class RestoreDecisionView(APIView):
    @extend_schema(request=DecideIn, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, pk: int):
        d = DecideIn(data=request.data)
        d.is_valid(raise_exception=True)
        r = RestoreRequest.objects.select_related("backup", "requested_by", "decided_by").filter(pk=pk).first()
        if r is None:
            raise ValidationFailure("Unknown request.", code="unknown_request")
        return Response(_restore(backups.decide_restore(actor=request.user, request=r, approve=d.validated_data["approve"], note=d.validated_data["note"])))


class SystemStatusView(APIView):
    """What is and is not connected, and how recent and how well tested the backups are."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from django.conf import settings
        rbac.require_perm(request.user, "core.backup.view")
        last = BackupRun.objects.filter(status="ok").first()
        tested = BackupRun.objects.filter(test_ok=True).first()
        return Response({
            "email_provider_connected": "console" not in settings.EMAIL_BACKEND and "locmem" not in settings.EMAIL_BACKEND,
            "sms_provider_connected": bool(getattr(settings, "SMS_PROVIDER", "")),
            "last_backup_at": last.created_at if last else None,
            "last_tested_restore_at": tested.tested_at if tested else None,
            "never_tested": last is not None and tested is None,
            "now": timezone.now(),
        })
