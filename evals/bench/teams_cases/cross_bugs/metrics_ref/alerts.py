"""Alerts: rules over a window's stats.

A rule is a dict {"name": metric name, "metric": "count" | "mean" | "max" | "p95", "op": ">=" or "<=", "limit": number,
"min_events": int (optional, default 1)}. Limits for durations are in SECONDS, for sizes in BYTES.
"""
from __future__ import annotations


def check(rule: dict, stats: dict) -> bool:
    """True if the rule fires on these stats: the window has at least min_events events and the stat compares true
    against the limit (>= fires when the stat is equal to the limit, <= likewise)."""
    if stats.get("count", 0) < rule.get("min_events", 1):
        return False
    value = stats[rule["metric"]]
    if rule["op"] == ">=":
        return value >= rule["limit"]
    if rule["op"] == "<=":
        return value <= rule["limit"]
    raise ValueError(f"bad op {rule['op']!r}")


def evaluate(rules: list[dict], per_name: dict[str, dict]) -> list[dict]:
    """The rules that fire: [{"name", "metric", "op", "limit", "value"}], sorted by name, then metric."""
    fired = []
    for r in rules:
        st = per_name.get(r["name"])
        if st is not None and check(r, st):
            fired.append({"name": r["name"], "metric": r["metric"], "op": r["op"], "limit": r["limit"], "value": st[r["metric"]]})
    return sorted(fired, key=lambda f: (f["name"], f["metric"]))


def severity(rule: dict, value: float) -> str:
    """'critical' if the value is at least twice the limit of a >= rule (or at most half the limit of a <= rule), else 'warning'."""
    if rule["op"] == ">=":
        return "critical" if value >= 2 * rule["limit"] else "warning"
    return "critical" if value <= rule["limit"] / 2 else "warning"


def merge_rules(base: list[dict], override: list[dict]) -> list[dict]:
    """Rules by (name, metric): an override replaces the base rule with the same pair, new pairs are added; the
    result is sorted by name, then metric."""
    merged = {(r["name"], r["metric"]): r for r in base}
    merged.update({(r["name"], r["metric"]): r for r in override})
    return [merged[k] for k in sorted(merged)]
