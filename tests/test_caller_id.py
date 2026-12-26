"""Day 18: the caller's phone number comes from the phone call, not from asking."""

from __future__ import annotations

import pytest

from app.telephony.caller_id import caller_phone_from_sip


@pytest.mark.parametrize(
    "raw",
    ["+916381695683", "916381695683", "06381695683", "6381695683", "+91 63816 95683"],
)
def test_indian_number_formats_all_become_the_ten_digits_callers_speak(raw: str) -> None:
    # Cancel looks bookings up by exact string, and spoken numbers are stored as 10 digits.
    assert caller_phone_from_sip({"sip.phoneNumber": raw}) == "6381695683"


@pytest.mark.parametrize("raw", ["1001", "anonymous", "", "+14155550100", "+9163816956831"])
def test_something_that_is_not_an_indian_number_is_ignored(raw: str) -> None:
    assert caller_phone_from_sip({"sip.phoneNumber": raw}) is None


def test_no_caller_id_attribute_means_none() -> None:
    assert caller_phone_from_sip({}) is None


def test_our_own_exotel_number_is_not_the_caller() -> None:
    # If Exotel sends its own number as the caller, using it would text payment links to us.
    attributes = {"sip.phoneNumber": "+914447612643"}
    assert caller_phone_from_sip(attributes, own_number="04447612643") is None
    assert caller_phone_from_sip(attributes, own_number="") == "4447612643"
