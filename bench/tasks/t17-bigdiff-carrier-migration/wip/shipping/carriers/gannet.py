"""Gannet carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "gannet"
BASE_CENTS = 610
PER_KG_CENTS = 95
HEAVY_KG = 30
HEAVY_SURCHARGE_CENTS = 1200

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      634 cents
#     0.5 kg      658 cents
#    0.75 kg      681 cents
#       1 kg      705 cents
#       2 kg      800 cents
#       3 kg      895 cents
#       4 kg      990 cents
#       5 kg     1085 cents
#       6 kg     1180 cents
#       7 kg     1275 cents
#       8 kg     1370 cents
#       9 kg     1465 cents
#      10 kg     1560 cents
#      11 kg     1655 cents
#      12 kg     1750 cents
#      13 kg     1845 cents
#      14 kg     1940 cents
#      15 kg     2035 cents
#      16 kg     2130 cents
#      17 kg     2225 cents
#      18 kg     2320 cents
#      19 kg     2415 cents
#      20 kg     2510 cents
#      21 kg     2605 cents
#      22 kg     2700 cents
#      23 kg     2795 cents
#      24 kg     2890 cents
#      25 kg     2985 cents
#      26 kg     3080 cents
#      27 kg     3175 cents
#      28 kg     3270 cents
#      29 kg     3365 cents
#      30 kg     3460 cents
#      35 kg     5135 cents
#      40 kg     5610 cents
#      45 kg     6085 cents
#      50 kg     6560 cents
#      60 kg     7510 cents
#      70 kg     8460 cents
#      80 kg     9410 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Gannet.

    Args:
        parcel: the parcel to ship.

    Returns:
        Quote with the carrier name and the price in integer cents.

    Raises:
        ValueError: if the parcel weight is not positive.
    """
    if parcel.weight_kg <= 0:
        raise ValueError("weight must be positive")
    weight = parcel.billable_kg()
    cost = BASE_CENTS + PER_KG_CENTS * weight
    if weight > HEAVY_KG:
        cost += HEAVY_SURCHARGE_CENTS
    return Quote(NAME, int(round(cost)))


def rate(weight_kg: float) -> int:
    """Legacy shim: price in cents for a small parcel weighing ``weight_kg``."""
    return quote(Parcel(weight_kg)).cents


def describe() -> str:
    """One-line human description used by the admin UI."""
    return f"{NAME}: {BASE_CENTS}c + {PER_KG_CENTS}c/kg"
