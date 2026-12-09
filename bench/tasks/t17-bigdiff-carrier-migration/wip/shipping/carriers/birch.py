"""Birch carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "birch"
BASE_CENTS = 500
PER_KG_CENTS = 110
FUEL_RATE = 0.08

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      570 cents
#     0.5 kg      599 cents
#    0.75 kg      629 cents
#       1 kg      659 cents
#       2 kg      778 cents
#       3 kg      896 cents
#       4 kg     1015 cents
#       5 kg     1134 cents
#       6 kg     1253 cents
#       7 kg     1372 cents
#       8 kg     1490 cents
#       9 kg     1609 cents
#      10 kg     1728 cents
#      11 kg     1847 cents
#      12 kg     1966 cents
#      13 kg     2084 cents
#      14 kg     2203 cents
#      15 kg     2322 cents
#      16 kg     2441 cents
#      17 kg     2560 cents
#      18 kg     2678 cents
#      19 kg     2797 cents
#      20 kg     2916 cents
#      21 kg     3035 cents
#      22 kg     3154 cents
#      23 kg     3272 cents
#      24 kg     3391 cents
#      25 kg     3510 cents
#      26 kg     3629 cents
#      27 kg     3748 cents
#      28 kg     3866 cents
#      29 kg     3985 cents
#      30 kg     4104 cents
#      35 kg     4698 cents
#      40 kg     5292 cents
#      45 kg     5886 cents
#      50 kg     6480 cents
#      60 kg     7668 cents
#      70 kg     8856 cents
#      80 kg    10044 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Birch.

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
