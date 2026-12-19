"""Aggregate: summarise events over a time window.

Stats are dicts {"count": int, "mean": float, "max": float, "p95": float, "unit": str} (values in the events' own unit:
seconds for durations, bytes for sizes), mean/max/p95 rounded to 3 decimals; a window with no events has count 0 and zeros.
"""
from __future__ import annotations

import math


def percentile(values: list[float], p: float = 95) -> float:
    """The p-th percentile by the nearest-rank method: the value at 1-based rank ceil(p / 100 * n) of the sorted values.
    ValueError for no values."""
    if not values:
        raise ValueError("no values")
    s = sorted(values)
    rank = math.ceil(p / 100 * len(s))
    return s[max(1, rank) - 1]


def window_stats(events: list[dict], start: int, end: int) -> dict:
    """Stats of the events with start <= ts < end (they should all be one metric)."""
    vals = [e["value"] for e in events if start <= e["ts"] < end]
    unit = events[0]["unit"] if events else "count"
    if not vals:
        return {"count": 0, "mean": 0.0, "max": 0.0, "p95": 0.0, "unit": unit}
    return {"count": len(vals), "mean": round(sum(vals) / len(vals), 3), "max": round(max(vals), 3),
            "p95": round(percentile(vals, 95), 3), "unit": unit}


def group_by_name(events: list[dict], groups: dict | None = None) -> dict[str, list[dict]]:
    """Events grouped by metric name, in the order they come. A new dict on every call unless one is passed in."""
    groups = {} if groups is None else groups
    for e in events:
        groups.setdefault(e["name"], []).append(e)
    return groups


def per_name_stats(events: list[dict], start: int, end: int) -> dict[str, dict]:
    """{metric name: window_stats} for the names that have at least one event in the window, sorted by name."""
    out = {}
    for name, evs in sorted(group_by_name(events).items()):
        st = window_stats(evs, start, end)
        if st["count"]:
            out[name] = st
    return out


def rate_per_minute(events: list[dict], start: int, end: int) -> float:
    """Events per minute in the window [start, end), rounded to 3 decimals. ValueError if end <= start."""
    if end <= start:
        raise ValueError("empty window")
    n = sum(1 for e in events if start <= e["ts"] < end)
    return round(n / ((end - start) / 60), 3)


def top_n(per_name: dict[str, dict], metric: str = "mean", n: int = 3) -> list[tuple[str, float]]:
    """The n names with the highest `metric`, as (name, value), highest first, ties by name."""
    rows = sorted(((name, st[metric]) for name, st in per_name.items()), key=lambda r: (-r[1], r[0]))
    return rows[:max(0, n)]


def moving_average(values: list[float], window: int) -> list[float]:
    """The mean of each full run of `window` consecutive values, rounded to 3 decimals ([] if fewer values than the
    window). ValueError if window < 1."""
    if window < 1:
        raise ValueError("window must be at least 1")
    return [round(sum(values[i:i + window]) / window, 3) for i in range(len(values) - window + 1)]
