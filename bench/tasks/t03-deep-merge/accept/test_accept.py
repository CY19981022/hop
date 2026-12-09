import copy

from confkit.merge import deep_merge


def test_nested_merge():
    assert deep_merge({"a": {"x": 1, "y": 2}}, {"a": {"y": 3}}) == {"a": {"x": 1, "y": 3}}


def test_lists_are_replaced():
    assert deep_merge({"hosts": ["a", "b"]}, {"hosts": ["c"]}) == {"hosts": ["c"]}


def test_none_deletes_key():
    assert deep_merge({"a": 1, "b": 2}, {"a": None}) == {"b": 2}
    assert deep_merge({"a": {"x": 1, "y": 2}}, {"a": {"x": None}}) == {"a": {"y": 2}}


def test_none_for_missing_key_adds_nothing():
    assert deep_merge({"a": 1}, {"zzz": None}) == {"a": 1}


def test_inputs_not_mutated():
    base = {"a": {"x": [1, 2]}, "k": 1}
    over = {"a": {"x": [3], "z": {"q": 1}}, "k": None}
    b0, o0 = copy.deepcopy(base), copy.deepcopy(over)
    out = deep_merge(base, over)
    assert base == b0 and over == o0
    out["a"]["z"]["q"] = 99
    assert over == o0
