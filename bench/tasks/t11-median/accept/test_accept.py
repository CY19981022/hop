import pytest

from statkit.basic import median


def test_odd_even_unsorted_floats():
    assert median([5, 1, 3]) == 3
    assert median([4, 1, 3, 2]) == 2.5
    assert median([1.5, 0.5]) == 1.0
    assert median([7]) == 7


def test_empty_raises():
    with pytest.raises(ValueError):
        median([])


def test_input_not_modified():
    xs = [3, 1, 2, 4]
    median(xs)
    assert xs == [3, 1, 2, 4]
