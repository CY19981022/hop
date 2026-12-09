import pytest

from envconf import get_bool


@pytest.mark.parametrize("raw", ["1", "true", "TRUE", "Yes", " on ", "oN"])
def test_true_values(monkeypatch, raw):
    monkeypatch.setenv("FLAG", raw)
    assert get_bool("FLAG") is True


@pytest.mark.parametrize("raw", ["0", "false", "False", "NO", " off\t"])
def test_false_values(monkeypatch, raw):
    monkeypatch.setenv("FLAG", raw)
    assert get_bool("FLAG", default=True) is False


def test_unset_and_empty_use_default(monkeypatch):
    monkeypatch.delenv("FLAG", raising=False)
    assert get_bool("FLAG") is False
    assert get_bool("FLAG", default=True) is True
    monkeypatch.setenv("FLAG", "")
    assert get_bool("FLAG", default=True) is True


def test_invalid_mentions_variable_name(monkeypatch):
    monkeypatch.setenv("MY_FLAG", "maybe")
    with pytest.raises(ValueError, match="MY_FLAG"):
        get_bool("MY_FLAG")
