"""Money formatting (accounting rule: half-up)."""

from decimal import ROUND_HALF_UP, Decimal


def format_money(x) -> str:
    d = Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{d:.2f}"
