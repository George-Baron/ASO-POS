from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models

from .scoping import TimeStamped


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email: str, password: str | None = None, **extra):
        if not email:
            raise ValueError("email is required")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str, **extra):
        extra.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, TimeStamped):
    """Email-login user. ``is_superuser`` marks a platform administrator (bootstrap and
    organisation/company creation only; day-to-day access is via scoped roles)."""

    email = models.EmailField(max_length=254, unique=True)  # always stored lower-case (see UserManager)
    full_name = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)
    is_superuser = models.BooleanField(default=False)

    # MFA (TOTP). Secrets are encrypted at rest with MFA_ENCRYPTION_KEY.
    mfa_enabled = models.BooleanField(default=False)
    mfa_secret_encrypted = models.TextField(blank=True)
    mfa_pending_secret_encrypted = models.TextField(blank=True)
    mfa_recovery_hashes = models.JSONField(default=list, blank=True)
    mfa_last_used_step = models.BigIntegerField(default=0)

    # Lockout
    failed_login_count = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []
    objects = UserManager()

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.email


class Invitation(TimeStamped):
    """Sign-up is by invitation only. ``assignments`` is a list of
    ``{"role": id, "company": id, "branch": id|null}`` applied on acceptance."""

    email = models.EmailField(max_length=254)
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="invitations_sent")
    assignments = models.JSONField(default=list)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"Invitation({self.email})"


class UserSession(models.Model):
    """Server-side record per login session, so users can list and revoke sessions."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sessions_tracked")
    session_key = models.CharField(max_length=40, unique=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
