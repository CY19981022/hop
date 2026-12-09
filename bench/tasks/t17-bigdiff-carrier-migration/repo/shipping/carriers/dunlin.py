"""Dunlin carrier rates."""

NAME = "dunlin"
BASE_CENTS = 420
PER_KG_CENTS = 125
HEAVY_KG = 15
HEAVY_SURCHARGE_CENTS = 600


def rate(weight_kg):
    """Legacy API: price in cents for a parcel weighing weight_kg."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    cost = BASE_CENTS + PER_KG_CENTS * weight_kg
    if weight_kg > HEAVY_KG:
        cost += HEAVY_SURCHARGE_CENTS
    return int(round(cost))
