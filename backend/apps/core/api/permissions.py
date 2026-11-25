from rest_framework.permissions import BasePermission

from apps.core.services import audit, rbac


class MfaEnrolmentComplete(BasePermission):
    """Users whose role requires MFA may only reach MFA-enrolment endpoints until they enrol."""

    message = "Your role requires multi-factor authentication. Enrol before continuing."
    code = "mfa_enrolment_required"

    def has_permission(self, request, view):
        if getattr(view, "mfa_exempt", False):
            return True
        user = request.user
        if not user.is_authenticated:
            return True  # IsAuthenticated handles anonymous users
        return not (not user.mfa_enabled and rbac.user_requires_mfa(user))


class ActionPermission(BasePermission):
    """Looks up ``view.permission_map[view.action]``. Missing entry = deny (fail closed).
    List-style actions pass if the user holds the permission in any scope; the queryset is then
    narrowed to the user's scope. Object actions check the permission in the object's own scope."""

    def has_permission(self, request, view):
        perm = getattr(view, "permission_map", {}).get(getattr(view, "action", None))
        if perm is None:
            return False
        return rbac.has_perm(request.user, perm)

    def has_object_permission(self, request, view, obj):
        perm = view.permission_map.get(view.action)
        company_id, branch_id = audit.scope_of(obj)
        if getattr(view, "company_level_permissions", False):  # records every branch may see (customers)
            return rbac.has_company_perm(request.user, perm, company_id)
        return rbac.has_perm(request.user, perm, company_id, branch_id)


class IsPlatformAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user.is_authenticated and request.user.is_superuser)
