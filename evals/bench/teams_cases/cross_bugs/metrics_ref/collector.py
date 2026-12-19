"""Collector: turn log lines into events.

A line is `<ts> <name> <number><unit>`: ts whole seconds since the epoch, name letters/digits/dots/dashes/underscores,
unit one of ms s m h (a duration), b kb mb gb (a size) or nothing (a plain count).
An event is a dict {"name": str, "value": float, "unit": str, "ts": int} where durations are converted to seconds
(unit "s"), sizes to bytes (unit "b") and a plain count has unit "count".
"""
from __future__ import annotations

import re

from . import units

LINE = re.compile(r"^(\d+)\s+([\w.\-]+)\s+(-?\d+(?:\.\d+)?)([a-z]*)$")


def parse_line(line: str) -> dict:
    """One line -> an event dict (see the module docstring). ValueError for a line that does not fit or has another unit."""
    m = LINE.match(line.strip())
    if not m:
        raise ValueError(f"bad line: {line.strip()!r}")
    ts, name, num, unit = int(m.group(1)), m.group(2), float(m.group(3)), m.group(4)
    if unit in units.TIME:
        return {"name": name, "value": units.to_seconds(num, unit), "unit": "s", "ts": ts}
    if unit in units.SIZE:
        return {"name": name, "value": units.to_bytes(num, unit), "unit": "b", "ts": ts}
    if unit == "":
        return {"name": name, "value": num, "unit": "count", "ts": ts}
    raise ValueError(f"unknown unit {unit!r}")


def parse_log(text: str) -> tuple[list[dict], list[tuple[int, str]]]:
    """A whole log -> (events, errors). Blank lines and lines starting with '#' are skipped; a bad line is an error
    (its 1-based line number, the message) and does not stop the rest."""
    events, errors = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            events.append(parse_line(line))
        except ValueError as e:
            errors.append((n, str(e)))
    return events, errors


def names(events: list[dict]) -> list[str]:
    """The distinct metric names, sorted."""
    return sorted({e["name"] for e in events})
