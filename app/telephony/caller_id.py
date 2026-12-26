"""The caller's phone number, read from the phone call instead of asked for."""

from __future__ import annotations

import re
from collections.abc import Mapping


def _national(raw: str | None) -> str | None:
    """Ten digits for an Indian number written as +91…, 91…, 0… or plain; else None."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    # shortcut: Indian numbers only (as the booking prompt says), so a foreign caller is asked.
    return digits if len(digits) == 10 else None


def caller_phone_from_sip(attributes: Mapping[str, str], own_number: str = "") -> str | None:
    """The number to prefill from a SIP participant's attributes, or None to ask the caller.

    Stored as 10 digits because that is how spoken numbers are stored and cancel matches exactly.
    `own_number` is our Exotel number: if Exotel sends that as caller ID it is not the caller.
    """
    number = _national(attributes.get("sip.phoneNumber"))
    return None if number is None or number == _national(own_number) else number
