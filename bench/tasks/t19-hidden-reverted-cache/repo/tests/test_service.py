import pytest

from rates.service import get_rate


def test_usd():
    assert get_rate('USD') == 1.08


def test_unknown():
    with pytest.raises(KeyError):
        get_rate('XXX')
