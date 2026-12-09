"""Alder carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "alder"
BASE_CENTS = 450
PER_KG_CENTS = 120
HEAVY_KG = 20
HEAVY_SURCHARGE_CENTS = 900

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      480 cents
#     0.5 kg      510 cents
#    0.75 kg      540 cents
#       1 kg      570 cents
#       2 kg      690 cents
#       3 kg      810 cents
#       4 kg      930 cents
#       5 kg     1050 cents
#       6 kg     1170 cents
#       7 kg     1290 cents
#       8 kg     1410 cents
#       9 kg     1530 cents
#      10 kg     1650 cents
#      11 kg     1770 cents
#      12 kg     1890 cents
#      13 kg     2010 cents
#      14 kg     2130 cents
#      15 kg     2250 cents
#      16 kg     2370 cents
#      17 kg     2490 cents
#      18 kg     2610 cents
#      19 kg     2730 cents
#      20 kg     2850 cents
#      21 kg     3870 cents
#      22 kg     3990 cents
#      23 kg     4110 cents
#      24 kg     4230 cents
#      25 kg     4350 cents
#      26 kg     4470 cents
#      27 kg     4590 cents
#      28 kg     4710 cents
#      29 kg     4830 cents
#      30 kg     4950 cents
#      35 kg     5550 cents
#      40 kg     6150 cents
#      45 kg     6750 cents
#      50 kg     7350 cents
#      60 kg     8550 cents
#      70 kg     9750 cents
#      80 kg    10950 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Alder.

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
