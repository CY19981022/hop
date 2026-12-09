from decimal import Decimal

import pytest

from billing.money import format_money


@pytest.mark.parametrize(("value", "expected"), [
    (2.675, "2.68"),
    (0.125, "0.13"),
    (0.135, "0.14"),
    (2.5, "2.50"),
    (10, "10.00"),
    ("1.005", "1.01"),
    (Decimal("0.045"), "0.05"),
    (-0.125, "-0.13"),
    (1234567.891, "1234567.89"),
])
def test_half_up(value, expected):
    assert format_money(value) == expected
