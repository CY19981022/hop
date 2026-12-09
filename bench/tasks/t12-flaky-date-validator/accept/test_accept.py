import pytest

from dates.validate import is_valid_date


@pytest.mark.parametrize(("s", "ok"), [
    ("2000-02-29", True),
    ("2400-02-29", True),
    ("1900-02-29", False),
    ("2100-02-29", False),
    ("2024-02-29", True),
    ("2023-02-29", False),
    ("2026-04-31", False),
    ("2026-12-31", True),
    ("2026-13-01", False),
    ("abc", False),
])
def test_dates(s, ok):
    assert is_valid_date(s) is ok
