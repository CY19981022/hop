from decimal import ROUND_HALF_EVEN, Decimal


class Money:
    """Integer cents."""

    def __init__(self, cents):
        self.cents = int(cents)

    def __eq__(self, other):
        return isinstance(other, Money) and self.cents == other.cents

    def __repr__(self):
        return f"Money({self.cents})"

    def __add__(self, other):
        if not isinstance(other, Money):
            return NotImplemented
        return Money(self.cents + other.cents)

    def __sub__(self, other):
        if not isinstance(other, Money):
            return NotImplemented
        return Money(self.cents - other.cents)

    def __mul__(self, factor):
        if isinstance(factor, bool) or not isinstance(factor, (int, float, Decimal)):
            return NotImplemented
        exact = Decimal(self.cents) * (factor if isinstance(factor, Decimal) else Decimal(str(factor)))
        return Money(int(exact.quantize(Decimal(1), rounding=ROUND_HALF_EVEN)))

    __rmul__ = __mul__
