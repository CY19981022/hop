from metrics.parse import parse_line


def test_bracket_format_epoch_ms_utc():
    r = parse_line("[07/Dec/2026:09:00:00 +0800] WARN disk almost full")
    assert r == {"ts": 1796605200000, "level": "WARN", "msg": "disk almost full"}
    assert isinstance(r["ts"], int)


def test_bracket_negative_offset():
    r = parse_line("[06/Dec/2026:20:00:00 -0500] ERROR boom")
    assert r["ts"] == 1796605200000 and r["level"] == "ERROR"


def test_kv_format_unchanged():
    r = parse_line('2026-12-07T01:00:00Z level=INFO msg="hi"')
    assert r == {"ts": 1796605200000, "level": "INFO", "msg": "hi"}


def test_unknown_lines_return_none():
    assert parse_line("garbage") is None
    assert parse_line("") is None
