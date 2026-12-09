"""Cedar carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "cedar"
BASE_CENTS = 300
PER_KG_CENTS = 150
MIN_CHARGE_CENTS = 700

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      700 cents
#     0.5 kg      700 cents
#    0.75 kg      700 cents
#       1 kg      700 cents
#       2 kg      700 cents
#       3 kg      750 cents
#       4 kg      900 cents
#       5 kg     1050 cents
#       6 kg     1200 cents
#       7 kg     1350 cents
#       8 kg     1500 cents
#       9 kg     1650 cents
#      10 kg     1800 cents
#      11 kg     1950 cents
#      12 kg     2100 cents
#      13 kg     2250 cents
#      14 kg     2400 cents
#      15 kg     2550 cents
#      16 kg     2700 cents
#      17 kg     2850 cents
#      18 kg     3000 cents
#      19 kg     3150 cents
#      20 kg     3300 cents
#      21 kg     3450 cents
#      22 kg     3600 cents
#      23 kg     3750 cents
#      24 kg     3900 cents
#      25 kg     4050 cents
#      26 kg     4200 cents
#      27 kg     4350 cents
#      28 kg     4500 cents
#      29 kg     4650 cents
#      30 kg     4800 cents
#      35 kg     5550 cents
#      40 kg     6300 cents
#      45 kg     7050 cents
#      50 kg     7800 cents
#      60 kg     9300 cents
#      70 kg    10800 cents
#      80 kg    12300 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Cedar.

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
