from shipping.registry import cheapest


def test_cheapest_legacy():
    name, cents = cheapest(1)
    assert isinstance(name, str) and cents > 0
