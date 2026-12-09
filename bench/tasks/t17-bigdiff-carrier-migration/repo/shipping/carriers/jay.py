"""Jay carrier rates."""

NAME = "jay"
BASE_CENTS = 400
PER_KG_CENTS = 135
HEAVY_KG = 25
HEAVY_SURCHARGE_CENTS = 1000


def rate(weight_kg):
    """Legacy API: price in cents for a parcel weighing weight_kg."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    cost = BASE_CENTS + PER_KG_CENTS * weight_kg
    if weight_kg > HEAVY_KG:
        cost += HEAVY_SURCHARGE_CENTS
    return int(round(cost))
