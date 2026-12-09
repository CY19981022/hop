"""Alder carrier rates."""

NAME = "alder"
BASE_CENTS = 450
PER_KG_CENTS = 120
HEAVY_KG = 20
HEAVY_SURCHARGE_CENTS = 900


def rate(weight_kg):
    """Legacy API: price in cents for a parcel weighing weight_kg."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    cost = BASE_CENTS + PER_KG_CENTS * weight_kg
    if weight_kg > HEAVY_KG:
        cost += HEAVY_SURCHARGE_CENTS
    return int(round(cost))
