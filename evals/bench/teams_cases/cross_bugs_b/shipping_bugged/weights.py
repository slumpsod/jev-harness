"""Weights are carried in KILOGRAMS everywhere; pounds exist only at the edges (input and display)."""
from __future__ import annotations

LB = 0.45359237


def lb_to_kg(lb: float) -> float:
    """Pounds as kilograms."""
    return lb * LB


def kg_to_lb(kg: float) -> float:
    """Kilograms as pounds."""
    return kg / LB


def to_kg(value: float, unit: str) -> float:
    """A weight in 'kg', 'g' or 'lb' as kilograms. ValueError for another unit."""
    if unit == "kg":
        return value
    if unit == "g":
        return value / 1000
    if unit == "lb":
        return lb_to_kg(value)
    raise ValueError(f"not a weight unit: {unit!r}")


def fmt_kg(kg: float) -> str:
    """KILOGRAMS as text: under 1 kg in whole grams ('250g'), otherwise one decimal ('2.5kg')."""
    if kg < 1:
        return f"{round(kg * 1000)}g"
    return f"{kg:.1f}kg"
