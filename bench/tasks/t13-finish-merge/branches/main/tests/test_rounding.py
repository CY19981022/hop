from pricing.pricing import price


def test_half_up():
    assert price(2.675, 1) == 2.68
