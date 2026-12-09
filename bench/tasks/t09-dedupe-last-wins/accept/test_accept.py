from utils.dedupe import dedupe


def test_plain_values():
    assert dedupe([1, 2, 1, 3, 2]) == [1, 2, 3]
    assert dedupe([]) == []


def test_last_value_wins_first_position_kept():
    recs = [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}, {"id": 1, "v": "c"}]
    assert dedupe(recs, key=lambda r: r["id"]) == [{"id": 1, "v": "c"}, {"id": 2, "v": "b"}]


def test_key_function_case_insensitive():
    assert dedupe(["a", "B", "A"], key=str.lower) == ["A", "B"]


def test_accepts_generators():
    assert dedupe(x % 3 for x in range(7)) == [0, 1, 2]
