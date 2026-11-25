"""Company/branch row-level scoping (architecture §4.1).

Scoped models declare which lookups reach their company and branch. There is **no unscoped default**:
evaluating a queryset obtained from ``Model.objects`` without ``.for_user(user)`` or an explicit
``.unscoped()`` raises ``UnscopedAccessError``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.apps import apps
from django.db import models
from django.db.models import Q

from apps.core.exceptions import UnscopedAccessError


@dataclass
class Scope:
    """What a user may see. ``full_companies``: every branch of these companies.
    ``branches``: only these branches. ``everything``: platform administrator."""

    everything: bool = False
    full_companies: set[int] = field(default_factory=set)
    branches: set[int] = field(default_factory=set)
    branch_companies: set[int] = field(default_factory=set)

    @property
    def visible_companies(self) -> set[int]:
        return self.full_companies | self.branch_companies


def compute_scope(user) -> Scope:
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return Scope()
    if user.is_superuser:
        return Scope(everything=True)
    cached = getattr(user, "_scope_cache", None)
    if cached is not None:
        return cached
    RoleAssignment = apps.get_model("core", "RoleAssignment")
    scope = Scope()
    rows = RoleAssignment.objects.unscoped().filter(user_id=user.pk).values_list("company_id", "branch_id")
    for company_id, branch_id in rows:
        if branch_id is None:
            scope.full_companies.add(company_id)
        else:
            scope.branches.add(branch_id)
            scope.branch_companies.add(company_id)
    user._scope_cache = scope
    return scope


class ScopedQuerySet(models.QuerySet):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._scope_ok = False

    def _clone(self):
        clone = super()._clone()
        clone._scope_ok = self._scope_ok
        return clone

    def _guard(self):
        if not self._scope_ok:
            raise UnscopedAccessError(
                f"{self.model.__name__} is company/branch scoped: use .for_user(user) or .unscoped()."
            )

    # Every evaluation path that does not go through _fetch_all is guarded too.
    def _fetch_all(self):
        if self._result_cache is None:
            self._guard()
        super()._fetch_all()

    def count(self):
        if self._result_cache is None:
            self._guard()
        return super().count()

    def exists(self):
        if self._result_cache is None:
            self._guard()
        return super().exists()

    def aggregate(self, *args, **kwargs):
        self._guard()
        return super().aggregate(*args, **kwargs)

    def update(self, **kwargs):
        self._guard()
        return super().update(**kwargs)

    def delete(self):
        self._guard()
        return super().delete()

    # --- scope entry points ------------------------------------------------
    def unscoped(self):
        """Explicit, greppable opt-out. Use only in services, jobs and migrations."""
        clone = self._chain()
        clone._scope_ok = True
        return clone

    def for_user(self, user):
        scope = compute_scope(user)
        clone = self._chain()
        clone._scope_ok = True
        if scope.everything:
            return clone
        model = self.model
        company_lookup: str = model.SCOPE_COMPANY
        branch_lookup: str | None = getattr(model, "SCOPE_BRANCH", None)
        visibility = getattr(model, "SCOPE_VISIBILITY", "full")
        q = Q()
        company_ids = scope.visible_companies if visibility == "any" else scope.full_companies
        if company_ids:
            q |= Q(**{f"{company_lookup}__in": company_ids})
        if branch_lookup and scope.branches:
            q |= Q(**{f"{branch_lookup}__in": scope.branches})
        if not q:
            return clone.none()
        clone = clone.filter(q)
        if getattr(model, "SCOPE_DISTINCT", False):
            clone = clone.distinct()
        return clone


class ScopedManager(models.Manager.from_queryset(ScopedQuerySet)):  # type: ignore[misc]
    pass


class ScopedModel(models.Model):
    """Abstract base: subclasses set SCOPE_COMPANY (required) and SCOPE_BRANCH (optional)."""

    SCOPE_COMPANY: str = "company_id"
    SCOPE_BRANCH: str | None = None
    SCOPE_VISIBILITY: str = "full"  # "any": branch-only users also see the company-level record

    objects = ScopedManager()

    class Meta:
        abstract = True


class TimeStamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
