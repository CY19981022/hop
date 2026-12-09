from decimal import Decimal

import pytest

from shop.money import Money


def test_add_sub_and_type_errors():
    assert Money(100) + Money(5) == Money(105)
    assert Money(100) - Money(5) == Money(95)
    with pytest.raises(TypeError):
        Money(1) + 5


@pytest.mark.parametrize(("cents", "factor", "expected"), [
    (10, 2, 20),
    (5, 0.5, 2),
    (15, 0.5, 8),
    (50, 1.15, 58),
    (100, Decimal("0.125"), 12),
    (300, Decimal("0.0025"), 1),
    (7, 0, 0),
    (100, -0.5, -50),
])
def test_mul_rounds_half_even_exactly(cents, factor, expected):
    r = Money(cents) * factor
    assert r == Money(expected) and isinstance(r.cents, int)


def test_rmul_and_money_times_money():
    assert 2 * Money(3) == Money(6)
    with pytest.raises(TypeError):
        Money(2) * Money(3)
