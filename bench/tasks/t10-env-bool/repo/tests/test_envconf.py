from envconf import get_str


def test_get_str(monkeypatch):
    monkeypatch.setenv("X", "1")
    assert get_str("X") == "1"
