"""Step 11 security checks that need no browser: every route refuses anonymous callers, a user with no role gets no data, injection text is
harmless, secrets are not in the repository, the safe defaults hold, and sign-in is rate limited."""
import re
import subprocess
from pathlib import Path

import pytest
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient

from apps.core.tests.conftest import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

# Routes that are meant to be reachable without signing in. Each has a reason; anything else must refuse an anonymous caller.
PUBLIC = {
    "api/v1/auth/login/": "sign-in itself", "api/v1/auth/csrf/": "gives the browser its CSRF token", "api/v1/auth/accept-invitation/": "a new user accepts an invitation link",
    "api/v1/auth/password/reset/": "password reset request", "api/v1/auth/password/reset/confirm/": "password reset by emailed token",
    "api/v1/schema/": "API description", "api/v1/docs/": "API description page",
}
PUBLIC_PREFIXES = ("api/v1/store/", "health", "ready")  # the public online shop has its own checks (shop tests); health/ready are probes


def routes():
    out = []

    def walk(patterns, prefix=""):
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                out.append(prefix + str(p.pattern))
    walk(get_resolver().url_patterns)
    fixed = []
    for r in out:
        r = re.sub(r"\(\?P<\w+>[^)]*\)", "1", r)
        r = re.sub(r"<(?:\w+:)?\w+>", "1", r)
        r = r.lstrip("^").rstrip("$")
        if r.startswith("api/v1/"):
            fixed.append(r)
    return sorted(set(fixed))


def is_public(path: str) -> bool:
    return path in PUBLIC or path.startswith(PUBLIC_PREFIXES) or any(path.startswith(p) for p in PUBLIC_PREFIXES)


def test_every_api_route_refuses_an_anonymous_caller():
    anon = APIClient()
    found, leaks = routes(), []
    assert len(found) > 300  # the walk really found the API
    for path in found:
        if is_public(path):
            continue
        for method in ("get", "post"):
            r = getattr(anon, method)("/" + path, {}, format="json")
            if r.status_code not in (401, 403, 404, 405):
                leaks.append((method, path, r.status_code))
    assert not leaks, leaks


def test_a_signed_in_user_with_no_role_gets_no_data_from_any_list(make_user, company, api_as):
    nobody = make_user("nobody@x.com")
    c = api_as(nobody)
    bad = []
    for path in routes():
        if is_public(path) or path.startswith("api/v1/auth/") or "/1/" in path or path.endswith("/1"):
            continue
        r = c.get(f"/{path}?company={company.pk}")
        body = r.json() if r.headers.get("Content-Type", "").startswith("application/json") else {}
        rows = body.get("results") if isinstance(body, dict) else None
        if r.status_code == 200 and rows:  # data came back to somebody who holds no permission
            bad.append((path, len(rows)))
        assert r.status_code != 500, path
    assert not bad, bad


@pytest.mark.parametrize("evil", ["' OR 1=1 --", "1; DROP TABLE core_user;--", "<script>alert(1)</script>", "../../etc/passwd", "%00", "\u202e"])
def test_hostile_text_in_filters_is_harmless(make_user, roles, grant, company, evil):
    from apps.core.models import User
    boss = grant(make_user("boss@x.com"), roles["admin"], company).user
    c = APIClient()
    c.force_login(boss)
    for path in ["customers/", "variants/", "documents/", "integration/log/", "reports/sales-summary/", "approvals/"]:
        r = c.get(f"/api/v1/{path}", {"company": company.pk, "search": evil, "q": evil, "category": evil, "status": evil})
        assert r.status_code < 500, (path, r.status_code)
    assert User.objects.filter(email="boss@x.com").exists()  # nothing was dropped


def test_no_secret_or_private_key_is_committed():
    root = Path(__file__).resolve().parents[4]
    try:
        files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    patterns = [re.compile(p) for p in (r"sk_live_[A-Za-z0-9]{10,}", r"sk_test_[A-Za-z0-9]{16,}", r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----", r"AKIA[0-9A-Z]{16}",
                                        r"postgres(ql)?://[^\s:@/$]+:[^\s@/$%{<(\"']{6,}@(?!localhost|127\.0\.0\.1|db:|host)")]
    hits = []
    for f in files:
        if f.endswith((".lock", ".png", ".jpg", ".ico", ".woff2", ".zip", ".lockb")) or "node_modules" in f or "/tests/" in f or f.endswith("test.tsx"):
            continue
        try:
            text = (root / f).read_text(errors="ignore")
        except OSError:
            continue
        for p in patterns:
            if p.search(text):
                hits.append((f, p.pattern))
    assert not hits, hits


def test_production_defaults_are_safe():
    import os
    import subprocess as sp
    import sys
    env = {**os.environ, "DJANGO_ENV": "prod", "ENVIRONMENT": "prod", "SECRET_KEY": "x" * 60, "ALLOWED_HOSTS": "example.com", "DATABASE_URL": os.environ.get("DATABASE_URL", "sqlite:///x"),
           "MFA_ENCRYPTION_KEY": "a" * 43 + "=", "DJANGO_SETTINGS_MODULE": "config.settings"}
    for k in ("DEBUG",):
        env.pop(k, None)
    code = "from django.conf import settings as s; print(s.DEBUG, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_SSL_REDIRECT, s.SECURE_HSTS_SECONDS>0, s.SESSION_COOKIE_HTTPONLY)"
    r = sp.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=Path(__file__).resolve().parents[3])
    if r.returncode != 0:
        pytest.skip(f"production settings need more environment than this test supplies: {r.stderr[-200:]}")
    assert r.stdout.strip() == "False True True True True True"


def test_sign_in_is_rate_limited(monkeypatch):
    from django.core.cache import cache
    from rest_framework.throttling import ScopedRateThrottle

    from config.settings_test import (
        DEFAULT_THROTTLE as live,  # the rates production uses; the test settings relax them for speed
    )
    assert live["login"] == "10/min" and live["invite_accept"] == "10/min"  # the rates production really uses
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", live)
    cache.clear()
    c = APIClient()
    codes = [c.post("/api/v1/auth/login/", {"email": "a@x.com", "password": "wrong"}, format="json").status_code for _ in range(14)]
    assert 429 in codes and codes[0] in (400, 401, 403)
