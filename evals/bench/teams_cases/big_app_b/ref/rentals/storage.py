import datetime as dt
import json
import os

from . import models, pricing


class ShopError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _d(s):
    return None if s is None else dt.date.fromisoformat(s)


class Shop:
    def __init__(self, path):
        self.path = path
        self.items, self.customers, self.rentals = {}, {}, []
        if os.path.exists(path):
            try:
                data = json.load(open(path, encoding="utf-8"))
                self.items = {i["sku"]: i for i in data["items"]}
                self.customers = {c["cid"]: c for c in data["customers"]}
                self.rentals = [{**r, "start": _d(r["start"]), "due": _d(r["due"]), "returned": _d(r["returned"])} for r in data["rentals"]]
            except (ValueError, KeyError, TypeError, OSError) as e:
                raise ValueError(f"cannot read {path}: {e}") from None

    def _save(self):
        rows = [{**r, "start": r["start"].isoformat(), "due": r["due"].isoformat(), "returned": r["returned"].isoformat() if r["returned"] else None} for r in self.rentals]
        json.dump({"items": list(self.items.values()), "customers": list(self.customers.values()), "rentals": rows}, open(self.path, "w", encoding="utf-8"))

    def add_item(self, sku, name, category, daily_rate, qty=1, tags=()):
        i = models.make_item(sku, name, category, daily_rate, qty, tags)
        old = self.items.get(sku)
        if old:
            old["qty"] = min(50, old["qty"] + i["qty"])
            i = old
        else:
            self.items[sku] = i
        self._save()
        return dict(i)

    def add_customer(self, cid, name, phone, tier="regular"):
        c = models.make_customer(cid, name, phone, tier)
        if cid in self.customers:
            raise ShopError("duplicate_customer")
        self.customers[cid] = c
        self._save()
        return dict(c)

    def active_rentals(self, cid=None, sku=None):
        rows = [r for r in self.rentals if r["returned"] is None and (cid is None or r["cid"] == cid) and (sku is None or r["sku"] == sku)]
        return [dict(r) for r in sorted(rows, key=lambda r: (r["due"], r["sku"]))]

    def available(self, sku):
        return self.items[sku]["qty"] - sum(r["qty"] for r in self.active_rentals(sku=sku))

    def rent(self, sku, cid, today, days, qty=1):
        c = self.customers.get(cid)
        if c is None:
            raise ShopError("no_customer")
        if sku not in self.items:
            raise ShopError("no_item")
        mine = self.active_rentals(cid=cid)
        if any(models.days_late(r, today) > 0 for r in mine):
            raise ShopError("banned")
        if sum(r["qty"] for r in mine) + qty > (8 if c["tier"] == "gold" else 4):
            raise ShopError("limit")
        r = models.make_rental(sku, cid, today, days, qty)
        if qty > self.available(sku):
            raise ShopError("qty")
        rate = self.items[sku]["daily_rate"]
        dep = pricing.deposit_for(rate, qty)
        r["cost"] = pricing.rental_cost(rate, days, qty)
        r["deposit"] = round(dep / 2, 2) if c["tier"] == "gold" else dep
        self.rentals.append(r)
        self._save()
        return dict(r)

    def _find(self, sku, cid):
        for r in self.rentals:
            if r["sku"] == sku and r["cid"] == cid and r["returned"] is None:
                return r
        raise ShopError("no_rental")

    def return_item(self, sku, cid, today):
        r = self._find(sku, cid)
        r["returned"] = today
        r["late_fee"] = pricing.late_fee(self.items[sku]["daily_rate"], models.days_late(r, today), r["qty"])
        r["total_charge"] = round(r["cost"] + r["late_fee"], 2)
        self._save()
        return dict(r)

    def extend(self, sku, cid, today, extra_days):
        r = self._find(sku, cid)
        if not isinstance(extra_days, int) or not 1 <= extra_days <= 14:
            raise ValueError("extra days must be 1 to 14")
        if today > r["due"]:
            raise ShopError("late")
        if r["days"] + extra_days > 90:
            raise ShopError("too_long")
        r["days"] += extra_days
        r["due"] = r["start"] + dt.timedelta(days=r["days"])
        r["cost"] = pricing.rental_cost(self.items[sku]["daily_rate"], r["days"], r["qty"])
        self._save()
        return dict(r)
