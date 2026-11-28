"""Domain errors raised by services. The API layer maps them to HTTP responses."""


class DomainError(Exception):
    status_code = 400
    code = "domain_error"

    def __init__(self, message: str = "", *, code: str | None = None, extra: dict | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code
        if code:
            self.code = code
        self.extra = extra or {}


class ValidationFailure(DomainError):
    status_code = 400
    code = "validation_error"


class PermissionFailure(DomainError):
    status_code = 403
    code = "permission_denied"


class AuthFailure(DomainError):
    status_code = 401
    code = "authentication_failed"


class MfaRequired(DomainError):
    status_code = 403
    code = "mfa_required"


class AccountLocked(DomainError):
    status_code = 423
    code = "account_locked"


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class Conflict(DomainError):
    status_code = 409
    code = "conflict"


class UnscopedAccessError(RuntimeError):
    """Raised when a scoped model is queried without `.for_user()` or an explicit `.unscoped()`."""
