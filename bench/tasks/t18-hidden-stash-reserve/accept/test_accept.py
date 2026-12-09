import pytest

from inventory.stock import InsufficientStock, Stock
from pricing.round import round_cents


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_reserve_ids_and_available():
    s = Stock({'A': 5}, clock=Clock())
    assert s.reserve('A', 2) == 1
    assert s.reserve('A', 1) == 2
    assert s.available('A') == 2
    assert s.on_hand('A') == 5


def test_insufficient():
    s = Stock({'A': 2}, clock=Clock())
    s.reserve('A', 2)
    with pytest.raises(InsufficientStock):
        s.reserve('A', 1)


@pytest.mark.parametrize('bad', [0, -1, 1.5, '2'])
def test_bad_qty(bad):
    with pytest.raises(ValueError):
        Stock({'A': 9}, clock=Clock()).reserve('A', bad)


def test_holds_expire_after_15_minutes():
    c = Clock()
    s = Stock({'A': 1}, clock=c)
    s.reserve('A', 1)
    c.t += 14 * 60
    assert s.available('A') == 0
    c.t += 2 * 60
    assert s.available('A') == 1
    s.reserve('A', 1)


def test_release():
    s = Stock({'A': 1}, clock=Clock())
    rid = s.reserve('A', 1)
    s.release(rid)
    assert s.available('A') == 1


def test_rounding_fix_kept():
    assert round_cents(2.5) == 3
