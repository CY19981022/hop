"""Heron carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "heron"
BASE_CENTS = 350
PER_KG_CENTS = 130
FUEL_RATE = 0.05

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      402 cents
#     0.5 kg      436 cents
#    0.75 kg      470 cents
#       1 kg      504 cents
#       2 kg      640 cents
#       3 kg      777 cents
#       4 kg      914 cents
#       5 kg     1050 cents
#       6 kg     1186 cents
#       7 kg     1323 cents
#       8 kg     1460 cents
#       9 kg     1596 cents
#      10 kg     1732 cents
#      11 kg     1869 cents
#      12 kg     2006 cents
#      13 kg     2142 cents
#      14 kg     2278 cents
#      15 kg     2415 cents
#      16 kg     2552 cents
#      17 kg     2688 cents
#      18 kg     2824 cents
#      19 kg     2961 cents
#      20 kg     3098 cents
#      21 kg     3234 cents
#      22 kg     3370 cents
#      23 kg     3507 cents
#      24 kg     3644 cents
#      25 kg     3780 cents
#      26 kg     3916 cents
#      27 kg     4053 cents
#      28 kg     4190 cents
#      29 kg     4326 cents
#      30 kg     4462 cents
#      35 kg     5145 cents
#      40 kg     5828 cents
#      45 kg     6510 cents
#      50 kg     7192 cents
#      60 kg     8558 cents
#      70 kg     9922 cents
#      80 kg    11288 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Heron.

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
