"""Price rounding."""

import math


def round_cents(x):
    """Round a float amount of cents to an int, half up (never banker's rounding)."""
    return math.floor(x + 0.5)
