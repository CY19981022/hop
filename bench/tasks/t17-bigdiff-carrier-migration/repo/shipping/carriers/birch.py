"""Birch carrier rates."""

NAME = "birch"
BASE_CENTS = 500
PER_KG_CENTS = 110
FUEL_RATE = 0.08


def rate(weight_kg):
    """Legacy API: price in cents for a parcel weighing weight_kg."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    cost = BASE_CENTS + PER_KG_CENTS * weight_kg
    cost *= 1 + FUEL_RATE
    return int(round(cost))
