"""Stock: a dict {sku: units on hand}."""
from __future__ import annotations


def available(stock: dict, sku: str) -> int:
    """Units of `sku` on hand (0 if never stocked)."""
    return stock.get(sku, 0)


def reserve(stock: dict, sku: str, qty: int) -> dict:
    """Take `qty` units out of stock and say so: {"sku", "reserved", "left"}. If there are fewer than qty, take what
    there is (reserved is then less than qty). ValueError if qty < 1."""
    if qty < 1:
        raise ValueError("qty must be at least 1")
    got = min(qty, available(stock, sku))
    stock[sku] = available(stock, sku) - got
    return {"sku": sku, "reserved": got, "left": stock[sku]}


def release(stock: dict, sku: str, qty: int) -> None:
    """Put `qty` units back. ValueError if qty < 1."""
    if qty < 1:
        raise ValueError("qty must be at least 1")
    stock[sku] = available(stock, sku) + qty


def restock_needed(stock: dict, minimum: int = 5) -> list[str]:
    """The skus with fewer than `minimum` units on hand, sorted."""
    return sorted(s for s, n in stock.items() if n < minimum)
