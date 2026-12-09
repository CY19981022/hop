from shop.money import Money


def test_eq():
    assert Money(5) == Money(5)
    assert Money(5) != Money(6)


def test_add_sub():
    assert Money(100) + Money(5) == Money(105)
    assert Money(100) - Money(5) == Money(95)


def test_mul_by_int():
    assert Money(10) * 2 == Money(20)
