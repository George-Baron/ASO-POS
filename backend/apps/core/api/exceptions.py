from django.db import IntegrityError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.views import set_rollback

from apps.core.exceptions import DomainError


def exception_handler(exc, context):
    if isinstance(exc, DomainError):
        set_rollback()
        body = {"code": exc.code, "detail": exc.message, **exc.extra}
        return Response(body, status=exc.status_code)
    if isinstance(exc, IntegrityError):
        set_rollback()
        return Response(
            {"code": "conflict", "detail": "The change conflicts with existing data (duplicate or in use)."},
            status=409,
        )
    response = drf_exception_handler(exc, context)
    if response is not None and isinstance(response.data, dict) and "code" not in response.data:
        code = getattr(exc, "default_code", "error")
        response.data = {"code": code, **response.data}
    return response
