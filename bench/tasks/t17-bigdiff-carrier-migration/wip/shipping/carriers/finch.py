"""Finch carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "finch"
BASE_CENTS = 520
PER_KG_CENTS = 100
MIN_CHARGE_CENTS = 900

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      900 cents
#     0.5 kg      900 cents
#    0.75 kg      900 cents
#       1 kg      900 cents
#       2 kg      900 cents
#       3 kg      900 cents
#       4 kg      920 cents
#       5 kg     1020 cents
#       6 kg     1120 cents
#       7 kg     1220 cents
#       8 kg     1320 cents
#       9 kg     1420 cents
#      10 kg     1520 cents
#      11 kg     1620 cents
#      12 kg     1720 cents
#      13 kg     1820 cents
#      14 kg     1920 cents
#      15 kg     2020 cents
#      16 kg     2120 cents
#      17 kg     2220 cents
#      18 kg     2320 cents
#      19 kg     2420 cents
#      20 kg     2520 cents
#      21 kg     2620 cents
#      22 kg     2720 cents
#      23 kg     2820 cents
#      24 kg     2920 cents
#      25 kg     3020 cents
#      26 kg     3120 cents
#      27 kg     3220 cents
#      28 kg     3320 cents
#      29 kg     3420 cents
#      30 kg     3520 cents
#      35 kg     4020 cents
#      40 kg     4520 cents
#      45 kg     5020 cents
#      50 kg     5520 cents
#      60 kg     6520 cents
#      70 kg     7520 cents
#      80 kg     8520 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Finch.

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
