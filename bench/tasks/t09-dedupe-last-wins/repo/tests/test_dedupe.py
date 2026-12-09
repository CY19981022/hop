from utils.dedupe import dedupe


def test_ints():
    assert dedupe([1, 2, 1, 3, 2]) == [1, 2, 3]
