"""Gannet carrier rates."""

NAME = "gannet"
BASE_CENTS = 610
PER_KG_CENTS = 95
HEAVY_KG = 30
HEAVY_SURCHARGE_CENTS = 1200


def rate(weight_kg):
    """Legacy API: price in cents for a parcel weighing weight_kg."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    cost = BASE_CENTS + PER_KG_CENTS * weight_kg
    if weight_kg > HEAVY_KG:
        cost += HEAVY_SURCHARGE_CENTS
    return int(round(cost))
