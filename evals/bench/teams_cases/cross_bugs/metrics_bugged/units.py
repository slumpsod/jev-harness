"""Units: conversions and formatting. Durations are carried everywhere in SECONDS and sizes in BYTES."""
from __future__ import annotations

TIME = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
SIZE = {"b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}


def to_seconds(value: float, unit: str) -> float:
    """A duration in `unit` (ms, s, m or h) as seconds. ValueError for another unit."""
    if unit not in TIME:
        raise ValueError(f"not a time unit: {unit!r}")
    return value * TIME[unit]


def to_bytes(value: float, unit: str) -> float:
    """A size in `unit` (b, kb, mb or gb; 1 kb = 1024 b) as bytes. ValueError for another unit."""
    if unit not in SIZE:
        raise ValueError(f"not a size unit: {unit!r}")
    return value * SIZE[unit]


def fmt_duration(seconds: float) -> str:
    """SECONDS as text: under 1 s in whole milliseconds ('250ms'); under 60 s with one decimal ('1.5s');
    under an hour as minutes and two-digit seconds ('2m05s'); otherwise hours and two-digit minutes ('1h30m')."""
    if seconds < 1:
        return f"{round(seconds * 1000)}ms"
    if seconds < 60:
        return f"{seconds:.1f}s"
    if seconds < 3600:
        m, s = divmod(int(round(seconds)), 60)
        return f"{m}m{s:02d}s"
    h, rest = divmod(int(round(seconds)), 3600)
    return f"{h}h{rest // 60:02d}m"


def fmt_bytes(n: float) -> str:
    """BYTES as text: under 1024 as '512B'; else the largest unit that keeps the number at least 1, one decimal ('1.5KB')."""
    if n < 1024:
        return f"{int(n)}B"
    for unit, size in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if n >= size:
            return f"{n / size:.1f}{unit}"
    return f"{int(n)}B"


def parse_duration(text: str) -> float:
    """Seconds in a duration like '1h30m', '90s', '2m' or '1.5h' (a number and a unit, optionally several parts in
    the order h, m, s). ValueError for anything else, including ''."""
    import re
    t = text.strip()
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m)?(?:(\d+(?:\.\d+)?)s)?", t)
    if not t or not m:
        raise ValueError(f"not a duration: {text!r}")
    h, mi, s = (float(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def fmt_rate(per_second: float) -> str:
    """A rate per second as text: '2.5/s' when it is at least 1 per second, '1.2/min' when at least 1 per minute,
    otherwise '1.8/h' (one decimal; 0 is '0/s')."""
    if per_second == 0:
        return "0/s"
    if per_second >= 1:
        return f"{per_second:.1f}/s"
    if per_second * 60 >= 1:
        return f"{per_second * 60:.1f}/min"
    return f"{per_second * 3600:.1f}/h"
