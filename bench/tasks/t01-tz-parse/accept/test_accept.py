from datetime import datetime, timedelta, timezone

from todo.parser import parse_due

UTC = timezone.utc


def test_offset_normalised_to_utc():
    r = parse_due("2026-12-07T09:00:00+08:00")
    assert r == datetime(2026, 12, 7, 1, 0, tzinfo=UTC)
    assert r.utcoffset() == timedelta(0)


def test_negative_offset_crosses_midnight():
    r = parse_due("2026-12-07T23:30:00-05:00")
    assert r == datetime(2026, 12, 8, 4, 30, tzinfo=UTC)
    assert r.utcoffset() == timedelta(0)


def test_naive_is_utc():
    r = parse_due("2026-12-07T09:00:00")
    assert r.tzinfo is not None
    assert r.utcoffset() == timedelta(0)
    assert r.hour == 9


def test_z_suffix():
    r = parse_due("2026-12-07T09:00:00Z")
    assert r.utcoffset() == timedelta(0)
    assert r.hour == 9


def test_date_only():
    assert parse_due("2026-12-07") == datetime(2026, 12, 7, tzinfo=UTC)
