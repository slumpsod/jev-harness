"""Parser: order lines `ORDER-ID;SKU;QTY;WEIGHT` where WEIGHT is the weight of ONE item with its unit ('2.5kg', '300g', '4lb').

An order is a dict {"id": str, "sku": str, "qty": int, "weight_kg": float} (weight_kg of one item, in kilograms).
"""
from __future__ import annotations

import re

from . import weights

WEIGHT = re.compile(r"^(\d+(?:\.\d+)?)(kg|g|lb)$")


def parse_order(line: str) -> dict:
    """One line -> an order dict. ValueError for the wrong number of fields, an empty id or sku, a qty that is not a
    whole number of at least 1, or a weight that does not fit."""
    parts = [p.strip() for p in line.split(";")]
    if len(parts) != 4 or not parts[0] or not parts[1]:
        raise ValueError(f"bad order line: {line.strip()!r}")
    try:
        qty = int(parts[2])
    except ValueError:
        raise ValueError(f"bad quantity: {parts[2]!r}") from None
    if qty < 1:
        raise ValueError("quantity must be at least 1")
    m = WEIGHT.match(parts[3])
    if not m:
        raise ValueError(f"bad weight: {parts[3]!r}")
    return {"id": parts[0], "sku": parts[1], "qty": qty, "weight_kg": weights.to_kg(float(m.group(1)), m.group(2))}


def parse_batch(text: str) -> tuple[list[dict], list[tuple[int, str]]]:
    """A file of order lines -> (orders, errors). Blank lines and lines starting with '#' are skipped; a bad line is an
    error (its 1-based line number, the message) and does not stop the rest."""
    orders, errors = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            orders.append(parse_order(line))
        except ValueError as e:
            errors.append((n, str(e)))
    return orders, errors
