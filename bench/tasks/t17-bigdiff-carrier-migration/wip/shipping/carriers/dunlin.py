"""Dunlin carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "dunlin"
BASE_CENTS = 420
PER_KG_CENTS = 125
HEAVY_KG = 15
HEAVY_SURCHARGE_CENTS = 600

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      451 cents
#     0.5 kg      482 cents
#    0.75 kg      514 cents
#       1 kg      545 cents
#       2 kg      670 cents
#       3 kg      795 cents
#       4 kg      920 cents
#       5 kg     1045 cents
#       6 kg     1170 cents
#       7 kg     1295 cents
#       8 kg     1420 cents
#       9 kg     1545 cents
#      10 kg     1670 cents
#      11 kg     1795 cents
#      12 kg     1920 cents
#      13 kg     2045 cents
#      14 kg     2170 cents
#      15 kg     2295 cents
#      16 kg     3020 cents
#      17 kg     3145 cents
#      18 kg     3270 cents
#      19 kg     3395 cents
#      20 kg     3520 cents
#      21 kg     3645 cents
#      22 kg     3770 cents
#      23 kg     3895 cents
#      24 kg     4020 cents
#      25 kg     4145 cents
#      26 kg     4270 cents
#      27 kg     4395 cents
#      28 kg     4520 cents
#      29 kg     4645 cents
#      30 kg     4770 cents
#      35 kg     5395 cents
#      40 kg     6020 cents
#      45 kg     6645 cents
#      50 kg     7270 cents
#      60 kg     8520 cents
#      70 kg     9770 cents
#      80 kg    11020 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Dunlin.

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
