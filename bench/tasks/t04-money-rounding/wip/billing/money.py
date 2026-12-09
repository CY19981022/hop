"""Money formatting."""

from decimal import Decimal


def format_money(x) -> str:
    return f"{Decimal(str(x)).quantize(Decimal('0.01')):.2f}"
