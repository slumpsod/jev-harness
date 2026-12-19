from . import models, pricing


def late_report(shop, today):
    rows = []
    for r in shop.active_rentals():
        d = models.days_late(r, today)
        if d > 0:
            rows.append({"cid": r["cid"], "sku": r["sku"], "days_late": d, "fee": pricing.late_fee(shop.items[r["sku"]]["daily_rate"], d, r["qty"])})
    return sorted(rows, key=lambda r: (-r["days_late"], r["cid"], r["sku"]))


def revenue(rentals):
    return round(sum(r.get("cost", 0) + r.get("late_fee", 0) for r in rentals if r["returned"] is not None), 2)


def revenue_by_category(shop):
    out = {}
    for r in shop.rentals:
        if r["returned"] is not None:
            c = shop.items[r["sku"]]["category"]
            out[c] = round(out.get(c, 0) + r.get("cost", 0) + r.get("late_fee", 0), 2)
    return {c: out[c] for c in sorted(out)}


def utilisation(shop):
    total = sum(i["qty"] for i in shop.items.values())
    if not total:
        return 0.0
    return round(sum(r["qty"] for r in shop.active_rentals()) / total, 3)


def customer_summary(shop, cid, today):
    c = shop.customers[cid]
    act = shop.active_rentals(cid=cid)
    late = [r for r in act if models.days_late(r, today) > 0]
    return {"name": c["name"], "tier": c["tier"], "active": sum(r["qty"] for r in act), "late": len(late),
            "fees_due": round(sum(pricing.late_fee(shop.items[r["sku"]]["daily_rate"], models.days_late(r, today), r["qty"]) for r in late), 2)}
