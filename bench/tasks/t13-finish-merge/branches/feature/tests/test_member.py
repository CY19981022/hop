from pricing.pricing import price


def test_member():
    assert price(100, 1, member=True) == 90.0
