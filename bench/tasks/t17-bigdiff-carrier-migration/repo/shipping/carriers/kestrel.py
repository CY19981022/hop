"""Kestrel carrier rates."""

NAME = "kestrel"
BASE_CENTS = 440
PER_KG_CENTS = 128
FUEL_RATE = 0.1


def rate(weight_kg):
    """Legacy API: price in cents for a parcel weighing weight_kg."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    cost = BASE_CENTS + PER_KG_CENTS * weight_kg
    cost *= 1 + FUEL_RATE
    return int(round(cost))
