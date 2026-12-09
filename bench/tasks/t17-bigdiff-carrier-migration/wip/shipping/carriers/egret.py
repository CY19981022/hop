"""Egret carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "egret"
BASE_CENTS = 380
PER_KG_CENTS = 140
FUEL_RATE = 0.12

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      465 cents
#     0.5 kg      504 cents
#    0.75 kg      543 cents
#       1 kg      582 cents
#       2 kg      739 cents
#       3 kg      896 cents
#       4 kg     1053 cents
#       5 kg     1210 cents
#       6 kg     1366 cents
#       7 kg     1523 cents
#       8 kg     1680 cents
#       9 kg     1837 cents
#      10 kg     1994 cents
#      11 kg     2150 cents
#      12 kg     2307 cents
#      13 kg     2464 cents
#      14 kg     2621 cents
#      15 kg     2778 cents
#      16 kg     2934 cents
#      17 kg     3091 cents
#      18 kg     3248 cents
#      19 kg     3405 cents
#      20 kg     3562 cents
#      21 kg     3718 cents
#      22 kg     3875 cents
#      23 kg     4032 cents
#      24 kg     4189 cents
#      25 kg     4346 cents
#      26 kg     4502 cents
#      27 kg     4659 cents
#      28 kg     4816 cents
#      29 kg     4973 cents
#      30 kg     5130 cents
#      35 kg     5914 cents
#      40 kg     6698 cents
#      45 kg     7482 cents
#      50 kg     8266 cents
#      60 kg     9834 cents
#      70 kg    11402 cents
#      80 kg    12970 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Egret.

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
    cost *= 1 + FUEL_RATE
    return Quote(NAME, int(round(cost)))


def rate(weight_kg: float) -> int:
    """Legacy shim: price in cents for a small parcel weighing ``weight_kg``."""
    return quote(Parcel(weight_kg)).cents


def describe() -> str:
    """One-line human description used by the admin UI."""
    return f"{NAME}: {BASE_CENTS}c + {PER_KG_CENTS}c/kg"
