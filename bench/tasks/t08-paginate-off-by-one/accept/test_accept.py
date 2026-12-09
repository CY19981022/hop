import pytest

from utils.paging import paginate

ITEMS = list(range(1, 8))


def test_pages():
    assert paginate(ITEMS, 1, 3) == [1, 2, 3]
    assert paginate(ITEMS, 2, 3) == [4, 5, 6]
    assert paginate(ITEMS, 3, 3) == [7]


def test_beyond_last_is_empty():
    assert paginate(ITEMS, 4, 3) == []
    assert paginate([], 1, 3) == []


@pytest.mark.parametrize(("page", "per_page"), [(0, 3), (-1, 3), (1, 0), (1, -2)])
def test_invalid_raises(page, per_page):
    with pytest.raises(ValueError):
        paginate(ITEMS, page, per_page)
