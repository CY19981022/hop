"""Lark carrier rates (quote API).

Migrated from the legacy ``rate(weight_kg)`` function to ``quote(parcel)``.
Prices are integer cents. ``rate`` is kept as a thin shim for the old checkout.
"""

from __future__ import annotations

from shipping.api import Parcel, Quote

__all__ = ["NAME", "quote", "rate", "describe"]

NAME = "lark"
BASE_CENTS = 390
PER_KG_CENTS = 118
MIN_CHARGE_CENTS = 750

# Published rate card (actual weight, small box) - informational only:
#    0.25 kg      750 cents
#     0.5 kg      750 cents
#    0.75 kg      750 cents
#       1 kg      750 cents
#       2 kg      750 cents
#       3 kg      750 cents
#       4 kg      862 cents
#       5 kg      980 cents
#       6 kg     1098 cents
#       7 kg     1216 cents
#       8 kg     1334 cents
#       9 kg     1452 cents
#      10 kg     1570 cents
#      11 kg     1688 cents
#      12 kg     1806 cents
#      13 kg     1924 cents
#      14 kg     2042 cents
#      15 kg     2160 cents
#      16 kg     2278 cents
#      17 kg     2396 cents
#      18 kg     2514 cents
#      19 kg     2632 cents
#      20 kg     2750 cents
#      21 kg     2868 cents
#      22 kg     2986 cents
#      23 kg     3104 cents
#      24 kg     3222 cents
#      25 kg     3340 cents
#      26 kg     3458 cents
#      27 kg     3576 cents
#      28 kg     3694 cents
#      29 kg     3812 cents
#      30 kg     3930 cents
#      35 kg     4520 cents
#      40 kg     5110 cents
#      45 kg     5700 cents
#      50 kg     6290 cents
#      60 kg     7470 cents
#      70 kg     8650 cents
#      80 kg     9830 cents


def quote(parcel: Parcel) -> Quote:
    """Quote a parcel with Lark.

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
