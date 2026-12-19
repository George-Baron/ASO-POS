from __future__ import annotations

from rest_framework import serializers

from apps.core.models import (
    ApprovalDecision,
    ApprovalPolicy,
    ApprovalPolicyStep,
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


class ScopedPKField(serializers.PrimaryKeyRelatedField):
    """Related-object field that can only see rows inside the requesting user's scope."""

    def get_queryset(self):
        qs = super().get_queryset()
        return qs.for_user(self.context["request"].user)


class UniquenessMixin:
    """DRF's auto-generated uniqueness validators query the default manager. Uniqueness must be checked
    across *all* rows (not just the caller's scope), so make that explicit and greppable."""

    @staticmethod
    def _open_up(validators):
        for v in validators:
            qs = getattr(v, "queryset", None)
            if qs is not None and hasattr(qs, "unscoped"):
                v.queryset = qs.unscoped()
        return validators

    def get_fields(self):
        fields = super().get_fields()
        for f in fields.values():
            self._open_up(f.validators)
        return fields

    def get_validators(self):
        return self._open_up(super().get_validators())


class OrganisationSerializer(UniquenessMixin, serializers.ModelSerializer):
    class Meta:
        model = Organisation
        fields = ["id", "name", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class CompanySerializer(UniquenessMixin, serializers.ModelSerializer):
    organisation = serializers.PrimaryKeyRelatedField(queryset=Organisation.objects.unscoped())

    class Meta:
        model = Company
        fields = ["id", "organisation", "code", "name", "base_currency", "fiscal_year_start_month",
                  "auto_approve_doc_types", "approval_escalation_hours", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]


class BranchSerializer(UniquenessMixin, serializers.ModelSerializer):
    company = ScopedPKField(queryset=Company.objects)

    class Meta:
        model = Branch
        fields = ["id", "company", "code", "name", "is_active", "closed_at", "closed_reason", "created_at"]
        read_only_fields = ["id", "created_at", "is_active", "closed_at", "closed_reason"]  # open/close only through the close and reopen actions


class WarehouseSerializer(UniquenessMixin, serializers.ModelSerializer):
    branch = ScopedPKField(queryset=Branch.objects)

    class Meta:
        model = Warehouse
        fields = ["id", "company", "branch", "code", "name", "is_active", "created_at"]
        read_only_fields = ["id", "company", "created_at"]

    def validate(self, attrs):
        if "branch" in attrs:
            attrs["company"] = attrs["branch"].company
        return attrs


class StockLocationSerializer(UniquenessMixin, serializers.ModelSerializer):
    warehouse = ScopedPKField(queryset=Warehouse.objects)
    parent = ScopedPKField(queryset=StockLocation.objects, required=False, allow_null=True)

    class Meta:
        model = StockLocation
        fields = ["id", "company", "branch", "warehouse", "parent", "code", "name", "kind", "barcode", "sort_order",
                  "is_active", "created_at"]
        read_only_fields = ["id", "company", "branch", "created_at"]

    def validate(self, attrs):
        wh = attrs.get("warehouse") or (self.instance.warehouse if self.instance else None)
        parent = attrs.get("parent")
        if parent is not None and wh is not None and parent.warehouse_id != wh.pk:
            raise serializers.ValidationError({"parent": "Parent must be in the same warehouse."})
        if "warehouse" in attrs:
            attrs["company"], attrs["branch"] = wh.company, wh.branch
        return attrs


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "is_active", "mfa_enabled", "created_at"]
        read_only_fields = ["id", "email", "mfa_enabled", "created_at"]


class RoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = ["id", "name", "description", "permissions", "requires_mfa", "is_system"]
        read_only_fields = ["id", "is_system"]


class RoleAssignmentSerializer(UniquenessMixin, serializers.ModelSerializer):
    role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())
    user = serializers.PrimaryKeyRelatedField(queryset=User.objects.all())
    company = ScopedPKField(queryset=Company.objects)
    branch = ScopedPKField(queryset=Branch.objects, required=False, allow_null=True)

    class Meta:
        model = RoleAssignment
        fields = ["id", "user", "role", "company", "branch", "expires_at", "reason", "created_at"]
        read_only_fields = ["id", "created_at"]
        validators: list = []  # uniqueness is enforced by the service with a clear message


class IncompatibleRolePairSerializer(serializers.ModelSerializer):
    class Meta:
        model = IncompatibleRolePair
        fields = ["id", "role_a", "role_b", "reason"]
        read_only_fields = ["id", "role_a", "role_b"]


class IncompatiblePairCreateSerializer(serializers.Serializer):
    role_a = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())
    role_b = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())
    reason = serializers.CharField(required=False, allow_blank=True, max_length=300)


class InvitationAssignmentSerializer(serializers.Serializer):
    role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())
    company = ScopedPKField(queryset=Company.objects)
    branch = ScopedPKField(queryset=Branch.objects, required=False, allow_null=True)


class InvitationCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    assignments = InvitationAssignmentSerializer(many=True, allow_empty=False)


class InvitationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invitation
        fields = ["id", "email", "assignments", "expires_at", "accepted_at", "revoked_at", "created_at"]
        read_only_fields = fields


class AcceptInvitationSerializer(serializers.Serializer):
    token = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    full_name = serializers.CharField(max_length=200)


class ApprovalPolicyStepSerializer(serializers.ModelSerializer):
    approver_role = serializers.PrimaryKeyRelatedField(queryset=Role.objects.all())

    class Meta:
        model = ApprovalPolicyStep
        fields = ["order", "name", "approver_role"]


class ApprovalPolicySerializer(UniquenessMixin, serializers.ModelSerializer):
    company = ScopedPKField(queryset=Company.objects)
    steps = ApprovalPolicyStepSerializer(many=True)

    class Meta:
        model = ApprovalPolicy
        fields = ["id", "company", "doc_type", "name", "min_amount", "max_amount", "is_active",
                  "creator_cannot_approve", "poster_cannot_approve", "distinct_approvers", "steps"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        lo = attrs.get("min_amount", getattr(self.instance, "min_amount", 0))
        hi = attrs.get("max_amount", getattr(self.instance, "max_amount", None))
        if hi is not None and hi <= lo:
            raise serializers.ValidationError({"max_amount": "Must be greater than min_amount."})
        return attrs


class ApprovalDecisionSerializer(serializers.ModelSerializer):
    decided_by = serializers.StringRelatedField()

    class Meta:
        model = ApprovalDecision
        fields = ["step_order", "decided_by", "decision", "comment", "decided_at"]


class ApprovalRequestSerializer(serializers.ModelSerializer):
    requested_by = serializers.StringRelatedField()
    decisions = ApprovalDecisionSerializer(many=True, read_only=True)

    class Meta:
        model = ApprovalRequest
        fields = ["id", "reference", "company", "branch", "doc_type", "doc_id", "summary", "amount", "currency",
                  "status", "current_step", "requested_by", "decided_at", "created_at", "decisions"]
        read_only_fields = fields


class SubmitApprovalSerializer(serializers.Serializer):
    company = ScopedPKField(queryset=Company.objects)
    branch = ScopedPKField(queryset=Branch.objects, required=False, allow_null=True)
    doc_type = serializers.CharField(max_length=40)
    doc_id = serializers.CharField(max_length=64)
    amount = serializers.DecimalField(max_digits=20, decimal_places=4, min_value=0)
    currency = serializers.CharField(max_length=3, default="NGN")
    summary = serializers.CharField(max_length=300, required=False, allow_blank=True)
    poster = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False, allow_null=True)


class DecideSerializer(serializers.Serializer):
    comment = serializers.CharField(max_length=500, required=False, allow_blank=True)


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "title", "body", "link", "kind", "created_at", "read_at"]
        read_only_fields = fields


class AuditEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditEvent
        fields = ["id", "occurred_at", "actor_id", "actor_email", "company_id", "branch_id", "action",
                  "object_type", "object_id", "before", "after", "extra", "request_id", "ip", "terminal_id"]
        read_only_fields = fields


class NumberSequenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = NumberSequence
        fields = ["id", "company", "branch", "doc_type", "period", "prefix", "padding", "reset", "next_value"]
        read_only_fields = fields


class SessionSerializer(serializers.ModelSerializer):
    current = serializers.SerializerMethodField()

    class Meta:
        model = UserSession
        fields = ["id", "ip", "user_agent", "created_at", "last_seen_at", "current"]

    def get_current(self, obj) -> bool:
        return obj.session_key == self.context["request"].session.session_key


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False)
    otp = serializers.CharField(required=False, allow_blank=True, max_length=10)
    recovery_code = serializers.CharField(required=False, allow_blank=True, max_length=20)


class MfaCodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=10)


class MfaDisableSerializer(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False)


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False)
    new_password = serializers.CharField(trim_whitespace=False)
