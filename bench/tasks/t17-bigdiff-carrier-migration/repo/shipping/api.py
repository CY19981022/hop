"""New shipping quote API (replaces carrier.rate(weight_kg))."""

from __future__ import annotations

from dataclasses import dataclass

VOLUMETRIC_DIVISOR = 5000  # cm^3 per kg


@dataclass(frozen=True)
class Parcel:
    weight_kg: float
    length_cm: float = 1.0
    width_cm: float = 1.0
    height_cm: float = 1.0

    def billable_kg(self) -> float:
        """Billable weight: the larger of actual and volumetric weight."""
        volumetric = self.length_cm * self.width_cm * self.height_cm / VOLUMETRIC_DIVISOR
        return max(self.weight_kg, volumetric)


@dataclass(frozen=True)
class Quote:
    carrier: str
    cents: int
