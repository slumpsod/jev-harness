"""The seeded readings.csv for chain_control_b, and the reference solver for its 12 steps."""
from __future__ import annotations

import csv
import random
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITES = ["Harbour", "hill", "Mill", "ridge", "Quay", "dale"]
FIELDS = ["sensor_id", "site", "ts", "value", "unit", "flag"]


def generate(seed: int = 5521, n_sensors: int = 24, per: int = 30) -> list[list[str]]:
    rnd = random.Random(seed)
    rows = []
    for s in range(1, n_sensors + 1):
        site = SITES[s % len(SITES)]
        base = rnd.uniform(8, 26)
        for _ in range(per):
            c = rnd.gauss(base, 3.0)
            if rnd.random() < 0.03:
                c += rnd.choice([-1, 1]) * rnd.uniform(12, 25)       # an outlier
            unit = rnd.choice(["C", "c", "F", "C", "F"])
            v = c * 9 / 5 + 32 if unit.lower() == "f" else c
            val = f"{v:.2f}"
            r = rnd.random()
            if r < 0.04:
                val = rnd.choice(["", "NaN", "--", "err"])
            ts = f"2025-06-{rnd.randint(1, 28):02d}T{rnd.randint(0, 23):02d}:{rnd.choice(['00', '15', '30', '45'])}"
            row = [f"S{s:02d}", site, ts, val, unit, rnd.choice(["ok", "ok", "ok", "OK", "bad"])]
            if rnd.random() < 0.15:
                k = rnd.choice([0, 1, 4, 5])
                row[k] = " " + row[k] + "  "
            rows.append(row)
    for _ in range(30):                                           # a repeated (sensor, time): the first line is the right one
        j = rnd.randrange(len(rows))
        dup = list(rows[j])
        dup[3] = f"{rnd.uniform(-5, 40):.2f}"
        rows.insert(rnd.randrange(j + 1, len(rows) + 1), dup)
    rnd.shuffle(rows)
    return rows


def write(path: Path, seed: int = 5521) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        w.writerows(generate(seed))


def solve(path: Path) -> float:
    with open(path, newline="", encoding="utf-8") as f:
        rows = [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    for r in rows:                                                                       # 1
        r["site"], r["unit"], r["flag"] = r["site"].lower(), r["unit"].lower(), r["flag"].lower()
    ok = []                                                                              # 2
    for r in rows:
        try:
            v = float(r["value"])
        except ValueError:
            continue
        if v != v:
            continue
        r["value"] = v
        ok.append(r)
    for r in ok:                                                                         # 3
        if r["unit"] == "f":
            r["value"] = (r["value"] - 32) * 5 / 9
            r["unit"] = "c"
    rows = [r for r in ok if r["flag"] != "bad"]                                         # 4
    seen, kept = set(), []                                                               # 5
    for r in rows:
        key = (r["sensor_id"], r["ts"])
        if key not in seen:
            seen.add(key)
            kept.append(r)
    rows = [r for r in kept if 6 <= int(r["ts"][11:13]) <= 21]                           # 6
    by = defaultdict(list)
    for r in rows:
        by[r["sensor_id"]].append(r["value"])
    keep = {s for s, v in by.items() if sum(v) / len(v) >= 15}                           # 7
    rows = [r for r in rows if r["sensor_id"] in keep]
    by = defaultdict(list)
    for r in rows:
        by[r["sensor_id"]].append(r["value"])
    stats = {s: (statistics.mean(v), statistics.pstdev(v)) for s, v in by.items()}
    rows = [r for r in rows if abs(r["value"] - stats[r["sensor_id"]][0]) <= 2 * stats[r["sensor_id"]][1]]   # 8
    cnt = defaultdict(int)
    for r in rows:
        cnt[r["site"]] += 1
    rows = [r for r in rows if cnt[r["site"]] >= 20]                                     # 9
    mx = defaultdict(dict)
    for r in rows:
        mx[r["site"]][r["sensor_id"]] = max(mx[r["site"]].get(r["sensor_id"], float("-inf")), r["value"])
    tot = {s: sum(d.values()) for s, d in mx.items()}                                    # 10
    best = sorted(tot, key=lambda s: (-tot[s], s))[0]                                    # 11
    vals = [r["value"] for r in rows if r["site"] == best]
    return round(sum(vals) / len(vals), 3)                                               # 12


if __name__ == "__main__":
    write(HERE / "readings.csv")
    print(solve(HERE / "readings.csv"))
