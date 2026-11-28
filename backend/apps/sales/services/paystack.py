"""Paystack, the only place that talks to it. Test keys while testing: the secret key comes from the server's environment.

Amounts go to Paystack in kobo (the smallest unit): naira x 100. A payment is believed only when its signed message arrives
(``signature_ok``) or when we ask Paystack ourselves (``verify``); never because the customer's browser says so.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import urllib.error
import urllib.request
from decimal import Decimal

from django.conf import settings

from apps.core.exceptions import Conflict

TIMEOUT = 15


def configured() -> bool:
    return bool(settings.PAYSTACK_SECRET_KEY)


def to_kobo(amount: Decimal) -> int:
    kobo = amount * 100
    if kobo != kobo.to_integral_value():
        raise Conflict("The amount cannot be sent to Paystack: it has fractions of a kobo.", code="bad_amount")
    return int(kobo)


def signature_ok(body: bytes, signature: str) -> bool:
    """Paystack signs the raw body with HMAC-SHA512 using the secret key."""
    key = settings.PAYSTACK_SECRET_KEY
    if not key or not signature:
        return False
    return hmac.compare_digest(hmac.new(key.encode(), body, hashlib.sha512).hexdigest(), signature.strip().lower())


def _call(method: str, path: str, payload: dict | None = None) -> dict:
    if not configured():
        raise Conflict("Online payment is not set up on this server yet.", code="paystack_not_configured")
    req = urllib.request.Request(settings.PAYSTACK_BASE_URL.rstrip("/") + path, method=method,
                                 data=json.dumps(payload).encode() if payload is not None else None,
                                 headers={"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 - fixed https base URL from settings
            body = json.loads(r.read().decode())
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise Conflict("Could not reach Paystack. Try again in a moment.", code="paystack_unreachable") from e
    if not body.get("status"):
        raise Conflict("Paystack refused the request: " + str(body.get("message", ""))[:200], code="paystack_refused")
    return body.get("data") or {}


def init_transaction(*, email: str, amount_kobo: int, reference: str, callback_url: str, currency: str = "NGN") -> dict:
    """Returns Paystack's ``data``: ``authorization_url`` to send the customer to, and ``access_code``."""
    return _call("POST", "/transaction/initialize", {"email": email, "amount": amount_kobo, "reference": reference,
                                                      "callback_url": callback_url, "currency": currency})


def verify(reference: str) -> dict:
    """Returns Paystack's ``data`` for the transaction: ``status`` ("success"), ``amount`` (kobo), ``currency``, ``reference``."""
    return _call("GET", f"/transaction/verify/{reference}")
