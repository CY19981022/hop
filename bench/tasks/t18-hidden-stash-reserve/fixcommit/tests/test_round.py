from pricing.round import round_cents


def test_half_up():
    assert round_cents(2.5) == 3
    assert round_cents(3.5) == 4
    assert round_cents(2.4) == 2
