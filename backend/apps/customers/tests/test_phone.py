import pytest

from apps.core.exceptions import ValidationFailure
from apps.customers.models.phone import normalise_phone


@pytest.mark.parametrize("raw,expected", [
    ("0803 123 4567", "+2348031234567"),
    ("08031234567", "+2348031234567"),
    ("+234 803-123-4567", "+2348031234567"),
    ("2348031234567", "+2348031234567"),
    ("00234 803 123 4567", "+2348031234567"),
    ("(0803) 123.4567", "+2348031234567"),
    ("+44 20 7946 0958", "+442079460958"),
    ("8031234567", "+2348031234567"),
])
def test_equivalent_numbers_normalise_to_one_form(raw, expected):
    assert normalise_phone(raw) == expected


@pytest.mark.parametrize("raw", ["abc", "123", "0803", "+", "+1234567890123456", "0803 123 4567 8999 12"])
def test_bad_numbers_are_refused(raw):
    with pytest.raises(ValidationFailure) as e:
        normalise_phone(raw)
    assert e.value.code == "bad_phone"


@pytest.mark.parametrize("raw", ["", "   ", None])
def test_blank_means_no_phone(raw):
    assert normalise_phone(raw) is None
