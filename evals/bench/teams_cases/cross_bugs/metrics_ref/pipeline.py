"""Pipeline: log text in, report text out."""
from __future__ import annotations

from . import aggregate, alerts, collector, report


def load_events(text: str) -> tuple[list[dict], list[str]]:
    """The events of a log and the messages of its bad lines ('line N: message')."""
    events, errors = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            event = collector.parse_line(line)
        except ValueError as e:
            errors.append(f"line {n}: {e}")
            continue
        events.append(event)
    return events, errors


def run(text: str, rules: list[dict], start: int, end: int) -> str:
    """Read the log, summarise the window [start, end) per metric, evaluate the rules, render. A log with bad lines
    gets one 'error: line N: message' line each, appended after the report."""
    events, errors = load_events(text)
    per_name = aggregate.per_name_stats(events, start, end)
    fired = alerts.evaluate(rules, per_name)
    out = report.render(per_name, fired, start, end)
    for e in errors:
        out += f"\nerror: {e}"
    return out
