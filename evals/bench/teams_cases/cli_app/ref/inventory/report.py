def low_stock(items, threshold=5):
    low = [i for i in items if i["qty"] < threshold]
    return sorted(low, key=lambda i: (i["qty"], i["name"].lower()))


def total_value(items):
    return round(sum(i["qty"] * i["price"] for i in items), 2)


def by_category(items):
    out = {}
    for i in items:
        c = i.get("category", "general").lower()
        d = out.setdefault(c, {"items": 0, "units": 0, "value": 0.0})
        d["items"] += 1
        d["units"] += i["qty"]
        d["value"] += i["qty"] * i["price"]
    return {c: {**out[c], "value": round(out[c]["value"], 2)} for c in sorted(out)}


def format_table(items):
    if not items:
        return "(no items)"
    lines = ["Name | Qty | Price | Category"]
    for i in items:
        lines.append(f"{i['name']} | {i['qty']} | {i['price']:.2f} | {i['category']}")
    return "\n".join(lines)
