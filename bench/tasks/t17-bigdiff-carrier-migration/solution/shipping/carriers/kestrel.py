"""Kestrel carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "kestrel"
BASE_CENTS = 440
PER_KG_CENTS = 128
FUEL_RATE = 0.1

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      519 cents
#     0.5 kg      554 cents
#    0.75 kg      590 cents
#       1 kg      625 cents
#       2 kg      766 cents
#       3 kg      906 cents
#       4 kg     1047 cents
#       5 kg     1188 cents
#       6 kg     1329 cents
#       7 kg     1470 cents
#       8 kg     1610 cents
#       9 kg     1751 cents
#      10 kg     1892 cents
#      11 kg     2033 cents
#      12 kg     2174 cents
#      13 kg     2314 cents
#      14 kg     2455 cents
#      15 kg     2596 cents
#      16 kg     2737 cents
#      17 kg     2878 cents
#      18 kg     3018 cents
#      19 kg     3159 cents
#      20 kg     3300 cents
#      21 kg     3441 cents
#      22 kg     3582 cents
#      23 kg     3722 cents
#      24 kg     3863 cents
#      25 kg     4004 cents
#      26 kg     4145 cents
#      27 kg     4286 cents
#      28 kg     4426 cents
#      29 kg     4567 cents
#      30 kg     4708 cents
#      35 kg     5412 cents
#      40 kg     6116 cents
#      45 kg     6820 cents
#      50 kg     7524 cents
#      60 kg     8932 cents
#      70 kg    10340 cents
#      80 kg    11748 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Kestrel.

    Args:
        parcel: the parcel to ship.

    Returns:
        Quote with the carrier name and the price in integer cents.

    Raises:
        ValueError: if the parcel weight is not positive.
    """
    if parcel.weight_kg <= 0:
        raise ValueError("weight must be positive")
    weight = parcel.weight_kg  # actual weight only: no volumetric pricing in this contract
    cost = BASE_CENTS + PER_KG_CENTS * weight
    cost *= 1 + FUEL_RATE
    return Quote(NAME, int(round(cost)))


def rate(weight_kg: float) -> int:
    """Legacy shim: price in cents for a small parcel weighing ``weight_kg``."""
    return quote(Parcel(weight_kg)).cents


def describe() -> str:
    """One-line human description used by the admin UI."""
    return f"{NAME}: {BASE_CENTS}c + {PER_KG_CENTS}c/kg"
