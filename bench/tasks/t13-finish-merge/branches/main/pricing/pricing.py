from decimal import ROUND_HALF_UP, Decimal


def price(base, qty):
    total = Decimal(str(base)) * qty
    return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
