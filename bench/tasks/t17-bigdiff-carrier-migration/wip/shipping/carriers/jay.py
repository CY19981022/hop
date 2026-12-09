"""Jay carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "jay"
BASE_CENTS = 400
PER_KG_CENTS = 135
HEAVY_KG = 25
HEAVY_SURCHARGE_CENTS = 1000

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      434 cents
#     0.5 kg      468 cents
#    0.75 kg      501 cents
#       1 kg      535 cents
#       2 kg      670 cents
#       3 kg      805 cents
#       4 kg      940 cents
#       5 kg     1075 cents
#       6 kg     1210 cents
#       7 kg     1345 cents
#       8 kg     1480 cents
#       9 kg     1615 cents
#      10 kg     1750 cents
#      11 kg     1885 cents
#      12 kg     2020 cents
#      13 kg     2155 cents
#      14 kg     2290 cents
#      15 kg     2425 cents
#      16 kg     2560 cents
#      17 kg     2695 cents
#      18 kg     2830 cents
#      19 kg     2965 cents
#      20 kg     3100 cents
#      21 kg     3235 cents
#      22 kg     3370 cents
#      23 kg     3505 cents
#      24 kg     3640 cents
#      25 kg     3775 cents
#      26 kg     4910 cents
#      27 kg     5045 cents
#      28 kg     5180 cents
#      29 kg     5315 cents
#      30 kg     5450 cents
#      35 kg     6125 cents
#      40 kg     6800 cents
#      45 kg     7475 cents
#      50 kg     8150 cents
#      60 kg     9500 cents
#      70 kg    10850 cents
#      80 kg    12200 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Jay.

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
