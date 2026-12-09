from inventory.stock import Stock


def test_on_hand():
    assert Stock({'A': 3}).on_hand('A') == 3
