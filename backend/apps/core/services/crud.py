"""Audited create/update used by the API for simple master-data objects."""

from __future__ import annotations

from typing import Any

from django.db import models, transaction

from . import audit


@transaction.atomic
def create_object(*, model: type[models.Model], data: dict[str, Any], actor) -> models.Model:
    obj = model(**data)
    obj.save()
    audit.record(action=f"{model._meta.model_name}.create", actor=actor, obj=obj, after=audit.snapshot(obj))
    return obj


@transaction.atomic
def update_object(*, obj: models.Model, data: dict[str, Any], actor) -> models.Model:
    before = audit.snapshot(obj)
    for key, value in data.items():
        setattr(obj, key, value)
    obj.save()
    audit.record(
        action=f"{obj._meta.model_name}.update", actor=actor, obj=obj, before=before, after=audit.snapshot(obj)
    )
    return obj
