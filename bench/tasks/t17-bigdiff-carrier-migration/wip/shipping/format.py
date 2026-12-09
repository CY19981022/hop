"""Formatting helpers for quotes."""

from __future__ import annotations


def cents(v: int) -> str:
    """Format integer cents as a decimal string."""
    return f"{v / 100:.2f}"


def quote_line(q) -> str:
    """Render one quote for the admin UI."""
    return f"{q.carrier:<10} {cents(q.cents):>9}"
