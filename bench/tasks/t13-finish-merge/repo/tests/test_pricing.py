from pricing.pricing import price


def test_basic():
    assert price(10, 2) == 20.0
