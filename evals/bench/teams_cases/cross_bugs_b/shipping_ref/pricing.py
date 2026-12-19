"""Pricing: money is in dollars rounded to cents; weights come in KILOGRAMS."""
from __future__ import annotations

import math

PRICES = {"widget": 4.50, "gadget": 12.00, "gizmo": 30.00}


def shipping_rate(weight_kg: float) -> float:
    """Shipping for a parcel weighing `weight_kg`: up to and including 1 kg 4.00; up to and including 5 kg 7.50; up to and
    including 20 kg 12.00; above that 12.00 plus 0.50 for each started kilogram over 20. ValueError for 0 or less."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    if weight_kg <= 1:
        return 4.0
    if weight_kg <= 5:
        return 7.5
    if weight_kg <= 20:
        return 12.0
    return round(12.0 + 0.5 * math.ceil(weight_kg - 20), 2)


def apply_discount(price: float, percent: float) -> float:
    """`price` less `percent` per cent, rounded to cents. ValueError if percent is not between 0 and 100."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return round(price * (1 - percent / 100), 2)


def line_total(unit_price: float, qty: int, discount: float = 0.0) -> float:
    """What `qty` items cost at `unit_price` with `discount` per cent off the total (no discount by default)."""
    return apply_discount(unit_price * qty, discount)


def volume_discount(qty: int) -> float:
    """The per cent off for an order of `qty` items: none below 10, 5 from 10 to 49, 10 from 50 up."""
    if qty >= 50:
        return 10.0
    if qty >= 10:
        return 5.0
    return 0.0


def order_cost(order: dict) -> dict:
    """{"items": line total after the volume discount, "shipping": shipping_rate of the whole order's weight (one
    item's weight times qty), "total": their sum}. ValueError for an unknown sku."""
    if order["sku"] not in PRICES:
        raise ValueError(f"unknown sku {order['sku']!r}")
    items = line_total(PRICES[order["sku"]], order["qty"], volume_discount(order["qty"]))
    ship = shipping_rate(order["weight_kg"] * order["qty"])
    return {"items": items, "shipping": ship, "total": round(items + ship, 2)}
