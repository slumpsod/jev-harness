"""Writes metrics_bugged/ from metrics_ref/ by 8 seeded edits (4 local, 4 across module interfaces). Run once; the output is committed."""
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
EDITS = [
    # local
    ("aggregate.py", "    rank = math.ceil(p / 100 * len(s))\n", "    rank = int(p / 100 * len(s))\n"),
    ("alerts.py", '        return value >= rule["limit"]', '        return value > rule["limit"]'),
    ("aggregate.py", "def group_by_name(events: list[dict], groups: dict | None = None)", "def group_by_name(events: list[dict], groups: dict = {})"),
    ("aggregate.py", "    groups = {} if groups is None else groups\n", ""),
    ("aggregate.py", "def percentile(values: list[float], p: float = 95)", "def percentile(values: list[float], p: float = 90)"),
    # across interfaces
    ("report.py", "        return units.fmt_duration(value)", "        return units.fmt_duration(value * 1000)"),
    ("pipeline.py", "per_name = aggregate.per_name_stats(events, start, end)", "per_name = aggregate.per_name_stats(events, end, start)"),
    ("pipeline.py", "            event = collector.parse_line(line)\n", "            name, value, unit, ts = collector.parse_line(line)\n            event = {\"name\": name, \"value\": value, \"unit\": unit, \"ts\": ts}\n"),
    ("alerts.py", '"limit": r["limit"], "value"', '"lim": r["limit"], "value"'),
]
src, dst = HERE / "metrics_ref", HERE / "metrics_bugged"
if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
for f, a, b in EDITS:
    t = (dst / f).read_text()
    assert t.count(a) == 1, (f, a)
    (dst / f).write_text(t.replace(a, b), newline="\n") if False else (dst / f).write_bytes(t.replace(a, b).encode())
