"""datekit: small date helpers and a booking schedule. Every function's docstring says what it is meant to do."""
from __future__ import annotations

import datetime as dt
import re

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def is_leap(year: int) -> bool:
    """Leap years: divisible by 4, except centuries, except centuries divisible by 400 (1900 no, 2000 yes)."""
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    """Days in a month (1-12); ValueError for any other month."""
    if not 1 <= month <= 12:
        raise ValueError("month must be 1 to 12")
    if month == 2:
        return 29 if is_leap(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def quarter_of(d: dt.date) -> int:
    """The calendar quarter (1-4) a date is in."""
    return (d.month - 1) // 3 + 1


def weekday_name(d: dt.date) -> str:
    """'Monday' ... 'Sunday'."""
    return DAYS[d.weekday()]


def parse_date(text: str, dayfirst: bool = False) -> dt.date:
    """Read '2025-03-09' (ISO), or '09/03/2025' / '03/09/2025' (dayfirst says which is the day, month first by
    default). ValueError for anything else, including dates that do not exist."""
    t = text.strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
        if not m:
            raise ValueError(f"not a date: {text!r}")
        a, b, y = (int(x) for x in m.groups())
        d, mo = (a, b) if dayfirst else (b, a)
    return dt.date(y, mo, d)


def days_between(a: dt.date, b: dt.date) -> int:
    """How many days from `a` to `b` (negative if b is before a)."""
    return (b - a).days


def age_on(birth: dt.date, on: dt.date) -> int:
    """Whole years old on the date `on` (a birthday counts from its own day); ValueError if `on` is before birth."""
    if days_between(birth, on) < 0:
        raise ValueError("born after that date")
    years = on.year - birth.year
    if (on.month, on.day) < (birth.month, birth.day):
        years -= 1
    return years


def add_months(d: dt.date, months: int = 1) -> dt.date:
    """The same day `months` later (earlier if negative); when that month is too short, its last day:
    Jan 31 + 1 month -> Feb 28 (29 in a leap year)."""
    idx = d.year * 12 + (d.month - 1) + months
    y, m = divmod(idx, 12)
    return dt.date(y, m + 1, min(d.day, days_in_month(y, m + 1)))


def next_weekday(d: dt.date, weekday: int = 0, include_today: bool = False) -> dt.date:
    """The next date (0 = Monday ... 6 = Sunday) falling on `weekday`; today itself only if include_today."""
    ahead = (weekday - d.weekday()) % 7
    if ahead == 0 and not include_today:
        ahead = 7
    return d + dt.timedelta(days=ahead)


def last_n_days(end: dt.date, n: int) -> list[dt.date]:
    """The n days up to and including `end`, oldest first (n=3, end the 10th -> the 8th, 9th, 10th). [] for n <= 0."""
    return [end - dt.timedelta(days=i) for i in range(n - 1, -1, -1)] if n > 0 else []


def business_days_between(a: dt.date, b: dt.date) -> int:
    """Monday-to-Friday days from `a` up to but not including `b` (0 if b is not after a)."""
    n, d = 0, a
    while d < b:
        if d.weekday() < 5:
            n += 1
        d += dt.timedelta(days=1)
    return n


def format_range(a: dt.date, b: dt.date) -> str:
    """'3-7 Mar 2025' within a month, '28 Feb - 3 Mar 2025' across months, '30 Dec 2025 - 2 Jan 2026' across years;
    one day alone is '3 Mar 2025'. ValueError if b is before a."""
    if b < a:
        raise ValueError("range ends before it starts")
    mon = lambda d: d.strftime("%b")  # noqa: E731
    if a == b:
        return f"{a.day} {mon(a)} {a.year}"
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day}-{b.day} {mon(a)} {a.year}"
    if a.year == b.year:
        return f"{a.day} {mon(a)} - {b.day} {mon(b)} {a.year}"
    return f"{a.day} {mon(a)} {a.year} - {b.day} {mon(b)} {b.year}"


class Schedule:
    """Bookings of time slots (start, end as hours, 0-24, end after start); two bookings may not overlap, but one
    may start when another ends."""

    def __init__(self) -> None:
        self.events: dict[str, tuple[float, float]] = {}
        self._booked: set[tuple[float, float]] = set()

    def overlaps(self, start: float, end: float) -> bool:
        """True if (start, end) overlaps a booking."""
        return any(start < e and s < end for s, e in self._booked)

    def book(self, name: str, start: float, end: float) -> None:
        """Book a slot. ValueError for a bad slot, a name already booked, or an overlap."""
        if not (0 <= start < end <= 24):
            raise ValueError("bad slot")
        if name in self.events:
            raise ValueError("name already booked")
        if self.overlaps(start, end):
            raise ValueError("overlaps a booking")
        self.events[name] = (start, end)
        self._booked.add((start, end))

    def cancel(self, name: str) -> None:
        """Cancel a booking, freeing its slot. KeyError if there is none."""
        slot = self.events.pop(name)
        self._booked.discard(slot)

    def free_hours(self) -> float:
        """Hours of the day not booked."""
        return 24 - sum(e - s for s, e in self.events.values())

    def agenda(self) -> list[str]:
        """'09:00-10:30 Standup' lines, earliest first (hours may have halves: 9.5 is 09:30)."""
        def hm(h: float) -> str:
            return f"{int(h):02d}:{int(round((h - int(h)) * 60)):02d}"
        return [f"{hm(s)}-{hm(e)} {n}" for n, (s, e) in sorted(self.events.items(), key=lambda kv: kv[1])]
