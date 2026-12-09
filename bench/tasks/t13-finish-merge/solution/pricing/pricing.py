from decimal import ROUND_HALF_UP, Decimal


def price(base, qty, member=False):
    total = Decimal(str(base)) * qty
    if member:
        total *= Decimal("0.9")
    return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
