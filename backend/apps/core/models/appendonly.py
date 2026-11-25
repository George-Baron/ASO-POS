"""Shared base for append-only ledger tables (stock moves, journal entries): the ORM refuses edits and deletes;
each table also gets a database trigger in its migration."""

from __future__ import annotations

from apps.core.exceptions import DomainError

from .scoping import ScopedManager, ScopedModel, ScopedQuerySet


class LedgerImmutable(DomainError):
    status_code = 409
    code = "ledger_immutable"


class AppendOnlyQuerySet(ScopedQuerySet):
    def update(self, **kwargs):
        raise LedgerImmutable("Ledger rows cannot be updated; post a reversal instead.")

    def delete(self):
        raise LedgerImmutable("Ledger rows cannot be deleted; post a reversal instead.")

    def bulk_update(self, *a, **k):
        raise LedgerImmutable("Ledger rows cannot be updated; post a reversal instead.")


class AppendOnlyManager(ScopedManager.from_queryset(AppendOnlyQuerySet)):  # type: ignore[misc]
    pass


class AppendOnlyModel(ScopedModel):
    objects = AppendOnlyManager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise LedgerImmutable(f"{type(self).__name__} rows are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise LedgerImmutable(f"{type(self).__name__} rows cannot be deleted.")
