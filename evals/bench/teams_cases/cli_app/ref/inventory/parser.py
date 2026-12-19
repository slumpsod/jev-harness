import math


def parse_line(line):
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    parts = [p.strip() for p in s.split(",")]
    if len(parts) not in (3, 4):
        raise ValueError("expected name,qty,price[,category]")
    name, qty_s, price_s = parts[:3]
    if not name:
        raise ValueError("empty name")
    try:
        qty = int(qty_s)
    except ValueError:
        raise ValueError(f"bad quantity: {qty_s!r}") from None
    if qty < 0:
        raise ValueError("quantity must not be negative")
    try:
        price = float(price_s)
    except ValueError:
        raise ValueError(f"bad price: {price_s!r}") from None
    if math.isnan(price) or math.isinf(price) or price < 0:
        raise ValueError("price must be a finite number, not negative")
    category = (parts[3] if len(parts) == 4 and parts[3] else "general").lower()
    return {"name": name, "qty": qty, "price": price, "category": category}
