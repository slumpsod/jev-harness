"""Report: the text of a run."""
from __future__ import annotations

from . import units


def fmt_value(value: float, unit: str) -> str:
    """A stat value for people: seconds through units.fmt_duration, bytes through units.fmt_bytes, a count as a number."""
    if unit == "s":
        return units.fmt_duration(value * 1000)
    if unit == "b":
        return units.fmt_bytes(value)
    return f"{value:g}"


def render(per_name: dict[str, dict], fired: list[dict], start: int, end: int) -> str:
    """'window START-END', one line per metric 'NAME: n=COUNT mean=M max=X p95=P' (values through fmt_value), then
    one 'ALERT NAME METRIC OP LIMIT (value V)' line per fired alert (limit and value through fmt_value), lines joined by newlines.
    No metrics at all gives 'window START-END' and 'no events'."""
    lines = [f"window {start}-{end}"]
    if not per_name:
        lines.append("no events")
    for name, st in per_name.items():
        u = st["unit"]
        lines.append(f"{name}: n={st['count']} mean={fmt_value(st['mean'], u)} max={fmt_value(st['max'], u)} p95={fmt_value(st['p95'], u)}")
    for f in fired:
        u = per_name[f["name"]]["unit"]
        lines.append(f"ALERT {f['name']} {f['metric']} {f['op']} {fmt_value(f['limit'], u)} (value {fmt_value(f['value'], u)})")
    return "\n".join(lines)


def summary_line(per_name: dict[str, dict]) -> str:
    """'3 metrics, 120 events' ('1 metric, 1 event' in the singular, '0 metrics, 0 events' for none)."""
    n, e = len(per_name), sum(st["count"] for st in per_name.values())
    return f"{n} {'metric' if n == 1 else 'metrics'}, {e} {'event' if e == 1 else 'events'}"
