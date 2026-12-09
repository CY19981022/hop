from datetime import datetime, timezone

from todo.parser import parse_due


def test_naive():
    assert parse_due("2026-12-07T09:00:00") == datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)


def test_offset():
    expected = datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc)
    assert parse_due("2026-12-07T09:00:00+08:00") == expected
