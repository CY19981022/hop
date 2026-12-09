from shop.money import Money


def test_eq():
    assert Money(5) == Money(5)
    assert Money(5) != Money(6)
