from textkit.slug import slugify


def test_basic():
    assert slugify("Hello, World!") == "hello-world"


def test_symbols():
    assert slugify("  C++ & Rust -- 2026 ") == "c-rust-2026"
