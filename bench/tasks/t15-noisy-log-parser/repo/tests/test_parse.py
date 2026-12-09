from metrics.parse import parse_line


def test_kv_format():
    r = parse_line('2026-12-07T01:00:00Z level=INFO msg="hi"')
    assert r == {"ts": 1796605200000, "level": "INFO", "msg": "hi"}
