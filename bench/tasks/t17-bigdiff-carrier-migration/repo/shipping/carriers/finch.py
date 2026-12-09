"""Finch carrier rates."""

NAME = "finch"
BASE_CENTS = 520
PER_KG_CENTS = 100
MIN_CHARGE_CENTS = 900


def rate(weight_kg):
    """Legacy API: price in cents for a parcel weighing weight_kg."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    cost = BASE_CENTS + PER_KG_CENTS * weight_kg
    cost = max(cost, MIN_CHARGE_CENTS)
    return int(round(cost))
