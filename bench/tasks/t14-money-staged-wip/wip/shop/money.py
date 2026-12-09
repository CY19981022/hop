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
        # TODO(next): factor is int, float or Decimal. Do the math in Decimal (never float on cents) and
        # round the result HALF-EVEN to whole cents. Money * Money must stay a TypeError.
        return NotImplemented
