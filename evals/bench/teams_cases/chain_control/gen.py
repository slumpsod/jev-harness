"""The seeded orders.csv for chain_control, and the reference solver for the 12 steps (the answer the run is scored on)."""
from __future__ import annotations

import csv
import random
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGIONS = ["North", "south", "East", "west", "Central"]
PRODUCTS = ["anvil", "bolt", "crate", "drill", "ember", "flange", "gasket", "hinge"]
PRICE = {p: round(3 + 7.3 * i, 2) for i, p in enumerate(PRODUCTS)}
FIELDS = ["order_id", "customer", "region", "product", "qty", "unit_price", "date", "status"]


def generate(seed: int = 4107, n: int = 600) -> list[list[str]]:
    rnd = random.Random(seed)
    custs = [f"cust{i:02d}" for i in range(1, 41)]
    rows = []
    for i in range(1, n + 1):
        p = rnd.choice(PRODUCTS)
        row = [f"O{i:04d}", rnd.choice(custs), rnd.choice(REGIONS), p, str(rnd.choice([1, 2, 3, 4, 5, 8, 10, 12, 15, 20])),
               f"{PRICE[p] * rnd.uniform(0.9, 1.1):.2f}", f"2025-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}",
               rnd.choice(["shipped", "Shipped", "delivered", "DELIVERED", "pending", "cancelled", "returned"])]
        r = rnd.random()
        if r < 0.03:
            row[5] = rnd.choice(["", "n/a", "abc"])
        elif r < 0.06:
            row[4] = rnd.choice(["", "3.5", "two"])
        if rnd.random() < 0.15:
            k = rnd.choice([1, 2, 3, 7])
            row[k] = "  " + row[k] + " "
        rows.append(row)
    for _ in range(25):                      # repeated order ids (the later line is the right one)
        j = rnd.randrange(len(rows))
        dup = list(rows[j])
        dup[4] = str(rnd.choice([1, 2, 6, 11]))
        rows.insert(rnd.randrange(j, len(rows) + 1), dup)
    return rows


def write(path: Path, seed: int = 4107) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        w.writerows(generate(seed))


def solve(path: Path) -> float:
    with open(path, newline="", encoding="utf-8") as f:
        rows = [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    for r in rows:                                                                       # 1
        r["region"], r["status"] = r["region"].lower(), r["status"].lower()
    ok = []                                                                              # 2
    for r in rows:
        try:
            r["qty"], r["unit_price"] = int(r["qty"]), float(r["unit_price"])
        except ValueError:
            continue
        ok.append(r)
    last = {r["order_id"]: i for i, r in enumerate(ok)}                                 # 3
    rows = [r for i, r in enumerate(ok) if last[r["order_id"]] == i]
    rows = [r for r in rows if r["status"] in ("shipped", "delivered")]                  # 4
    for r in rows:                                                                       # 5
        r["total"] = r["qty"] * r["unit_price"]
    rows = [r for r in rows if "2025-04-01" <= r["date"] <= "2025-12-31"]                # 6
    by = defaultdict(float)
    for r in rows:
        by[r["customer"]] += r["total"]
    rows = [r for r in rows if by[r["customer"]] > 500]                                  # 7
    for r in rows:                                                                       # 8
        if r["qty"] >= 10:
            r["total"] *= 0.9
    reg = defaultdict(float)
    for r in rows:
        reg[r["region"]] += r["total"]
    worst = min(reg, key=lambda k: (reg[k], k))                                          # 9
    rows = [r for r in rows if r["region"] != worst]
    prod = defaultdict(float)
    for r in rows:
        prod[r["product"]] += r["total"]
    top = sorted(prod, key=lambda k: (-prod[k], k))[:3]                                  # 10
    rows = [r for r in rows if r["product"] in top]                                      # 11
    mean = sum(r["total"] for r in rows) / len(rows)
    return round(mean * len({r["customer"] for r in rows}), 2)                           # 12


if __name__ == "__main__":
    write(HERE / "orders.csv")
    print(solve(HERE / "orders.csv"))
