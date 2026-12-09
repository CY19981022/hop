"""Ibis carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "ibis"
BASE_CENTS = 470
PER_KG_CENTS = 115
MIN_CHARGE_CENTS = 800

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      800 cents
#     0.5 kg      800 cents
#    0.75 kg      800 cents
#       1 kg      800 cents
#       2 kg      800 cents
#       3 kg      815 cents
#       4 kg      930 cents
#       5 kg     1045 cents
#       6 kg     1160 cents
#       7 kg     1275 cents
#       8 kg     1390 cents
#       9 kg     1505 cents
#      10 kg     1620 cents
#      11 kg     1735 cents
#      12 kg     1850 cents
#      13 kg     1965 cents
#      14 kg     2080 cents
#      15 kg     2195 cents
#      16 kg     2310 cents
#      17 kg     2425 cents
#      18 kg     2540 cents
#      19 kg     2655 cents
#      20 kg     2770 cents
#      21 kg     2885 cents
#      22 kg     3000 cents
#      23 kg     3115 cents
#      24 kg     3230 cents
#      25 kg     3345 cents
#      26 kg     3460 cents
#      27 kg     3575 cents
#      28 kg     3690 cents
#      29 kg     3805 cents
#      30 kg     3920 cents
#      35 kg     4495 cents
#      40 kg     5070 cents
#      45 kg     5645 cents
#      50 kg     6220 cents
#      60 kg     7370 cents
#      70 kg     8520 cents
#      80 kg     9670 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Ibis.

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
    cost = max(cost, MIN_CHARGE_CENTS)
    return Quote(NAME, int(round(cost)))


def rate(weight_kg: float) -> int:
    """Legacy shim: price in cents for a small parcel weighing ``weight_kg``."""
    return quote(Parcel(weight_kg)).cents


def describe() -> str:
    """One-line human description used by the admin UI."""
    return f"{NAME}: {BASE_CENTS}c + {PER_KG_CENTS}c/kg"
