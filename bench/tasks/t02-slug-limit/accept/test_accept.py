import pytest

from textkit.slug import slugify


def test_short_unchanged():
    assert slugify("Hello, World!") == "hello-world"


def test_word_boundary_cut():
    s = slugify("the quick brown fox jumps over the lazy dog again and again")
    assert s == "the-quick-brown-fox-jumps-over-the-lazy"


@pytest.mark.parametrize("title", [
    "alpha beta gamma delta epsilon zeta eta theta iota kappa",
    "aaaaaaaaa bbbbbbbbb ccccccccc ddddddddd eeeeeeeee",
    "one two three four five six seven eight nine ten eleven twelve",
    "x" * 39 + " yy zz",
    "x" * 40 + " yy zz",
])
def test_limit_boundary_and_no_trailing_dash(title):
    full = slugify(title, max_len=10_000)
    s = slugify(title)
    assert len(s) <= 40
    assert not s.endswith("-") and s
    assert full == s or full.startswith(s + "-")


def test_single_long_word_hard_cut():
    assert slugify("x" * 100) == "x" * 40


def test_custom_max_len():
    assert slugify("hello wide world", max_len=10) == "hello-wide"
