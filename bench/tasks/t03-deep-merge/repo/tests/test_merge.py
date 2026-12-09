from confkit.merge import deep_merge


def test_override_wins():
    assert deep_merge({"a": 1}, {"a": 2}) == {"a": 2}


def test_nested():
    assert deep_merge({"a": {"x": 1, "y": 2}}, {"a": {"y": 3}}) == {"a": {"x": 1, "y": 3}}
