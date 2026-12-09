from billing.money import format_money


def test_simple():
    assert format_money(10) == "10.00"


def test_half_cent():
    assert format_money(2.675) == "2.68"
