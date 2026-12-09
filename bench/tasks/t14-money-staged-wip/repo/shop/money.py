class Money:
    """Integer cents."""

    def __init__(self, cents):
        self.cents = int(cents)

    def __eq__(self, other):
        return isinstance(other, Money) and self.cents == other.cents

    def __repr__(self):
        return f"Money({self.cents})"
