from metrics.rollup import per_level


def test_per_level():
    assert per_level([{"level": "INFO"}, None, {"level": "INFO"}]) == {"INFO": 2}
