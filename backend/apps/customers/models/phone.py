"""Phone normalisation: one canonical ``+<country><number>`` form so the same person cannot be added twice.

Numbers without a country code are treated as Nigerian (the default market). Other countries must be written with a
leading ``+`` or ``00``. Nigerian numbers are checked for the right length (13 digits with the 234 prefix); other
countries only for the E.164 maximum. This is a pragmatic rule set, not a full numbering-plan check (see KNOWN-GAPS).
"""

from __future__ import annotations

import re

from apps.core.exceptions import ValidationFailure

DEFAULT_CC = "234"
NG_DIGITS = 13  # 234 + 10 digits
_ALLOWED = re.compile(r"^\+?[\d\s\-.()]+$")


def normalise_phone(raw: str | None) -> str | None:
    """Return the canonical form, or ``None`` for a blank value. Raises ``bad_phone`` for anything unusable."""
    text = (raw or "").strip()
    if not text:
        return None
    if not _ALLOWED.match(text):
        raise ValidationFailure("Enter the phone number using digits only.", code="bad_phone")
    digits = re.sub(r"\D", "", text)
    if text.startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = DEFAULT_CC + digits[1:]
    elif digits.startswith(DEFAULT_CC) and len(digits) >= NG_DIGITS - 1:
        pass
    else:
        digits = DEFAULT_CC + digits
    if not 8 <= len(digits) <= 15 or digits.startswith("0"):
        raise ValidationFailure("That does not look like a valid phone number.", code="bad_phone")
    if digits.startswith(DEFAULT_CC) and len(digits) != NG_DIGITS:
        raise ValidationFailure("A Nigerian number has 10 digits after the country code.", code="bad_phone")
    return "+" + digits
