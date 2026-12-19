import datetime as dt

from .validation import normalize_name, valid_customer_id, valid_phone, valid_sku

CATEGORIES = ("power", "hand", "garden", "ladder")
TIERS = ("regular", "gold")


def make_item(sku, name, category, daily_rate, qty=1, tags=()):
    if not valid_sku(sku):
        raise ValueError("bad sku")
    name = " ".join(str(name).split())
    if not name:
        raise ValueError("empty name")
    if category not in CATEGORIES:
        raise ValueError("bad category")
    if isinstance(daily_rate, bool) or not isinstance(daily_rate, (int, float)) or not 0 < daily_rate <= 500:
        raise ValueError("bad rate")
    if isinstance(qty, bool) or not isinstance(qty, int) or not 0 <= qty <= 50:
        raise ValueError("bad qty")
    return {"sku": sku, "name": name, "category": category, "daily_rate": round(float(daily_rate), 2), "qty": qty,
            "tags": sorted({t.strip().lower() for t in tags if t and t.strip()})}


def make_customer(cid, name, phone, tier="regular"):
    if not valid_customer_id(cid):
        raise ValueError("bad id")
    if not valid_phone(phone):
        raise ValueError("bad phone")
    if tier not in TIERS:
        raise ValueError("bad tier")
    return {"cid": cid, "name": normalize_name(name), "phone": "".join(c for c in phone if c.isdigit() or c == "+"), "tier": tier}


def make_rental(sku, cid, start, days, qty=1):
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 90:
        raise ValueError("days must be 1 to 90")
    if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= 10:
        raise ValueError("qty must be 1 to 10")
    return {"sku": sku, "cid": cid, "start": start, "days": days, "due": start + dt.timedelta(days=days), "qty": qty, "returned": None}


def rental_status(r, today):
    if r["returned"] is not None:
        return "returned"
    if today > r["due"]:
        return "late"
    return "due_today" if today == r["due"] else "out"


def days_late(r, today):
    end = r["returned"] if r["returned"] is not None else today
    return max(0, (end - r["due"]).days)
