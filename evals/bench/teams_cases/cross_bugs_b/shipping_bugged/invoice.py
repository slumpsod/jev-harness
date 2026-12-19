"""Invoice: the text of one order."""
from __future__ import annotations

from . import pricing, stock as stockmod, weights


def render(order: dict, stock: dict, coupon_percent: float = 0.0) -> str:
    """Reserve the order's stock and print its invoice, lines joined by newlines:
      'Order ID: SKU x QTY'
      'Weight: W' (the whole order's weight through weights.fmt_kg)
      'Reserved: R of QTY' and ' (backorder: B)' appended when R < QTY, B being the shortfall
      'Left in stock: N' (the "left" figure the stock reports)
      'Items: $X.XX', 'Shipping: $X.XX', then 'Total: $X.XX' where the total is the items plus shipping with the coupon_percent
      taken off the whole through pricing.apply_discount (the line is left out when the coupon is 0)."""
    res = stockmod.reserve(stock, order["sku"], order["qty"])
    cost = pricing.order_cost(order)
    lines = [f"Order {order['id']}: {order['sku']} x {order['qty']}",
             f"Weight: {weights.fmt_kg(weights.kg_to_lb(order['weight_kg'] * order['qty']))}"]
    short = order["qty"] - res["reserved"]
    lines.append(f"Reserved: {res['reserved']} of {order['qty']}" + (f" (backorder: {short})" if short else ""))
    lines.append(f"Left in stock: {res.get('left', 0)}")
    lines += [f"Items: ${cost['items']:.2f}", f"Shipping: ${cost['shipping']:.2f}"]
    total = cost["total"]
    if coupon_percent:
        total = pricing.apply_discount(coupon_percent, total)
        lines.append(f"Coupon: {coupon_percent:g}%")
    lines.append(f"Total: ${total:.2f}")
    return "\n".join(lines)
