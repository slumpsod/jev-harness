"""Calendar: tasks the assistant does on a day ("tomorrow at 9, summarize my unread mail", "on the 20th, book the
flight"), made on the dashboard's Calendar page, from the command line, or by the assistant itself with the `calendar`
tool. The month view lists them, a day shows what is on it, and the dashboard starts each task when its time comes,
as a turn of its own, and keeps what it did.

workspace/calendar.db
  events  one per task: its title, the request (`prompt`), which day (`date`, YYYY-MM-DD) and time (`time`, HH:MM or
          empty: all day), an optional `repeat` (a cron expression or a phrase: "daily", "weekdays at 8:30"), the
          assistant it is pinned to (or none: Jev routes it as for any request), its status, and when it is due
  runs    one per run: when it was due, started and finished, how it went, the session it ran in (so History and the
          Review page have it like any other session) and the answer

A run is a turn of its own: a fresh Harness and session, so a task never reads or disturbs the conversation in the
chat. It sees what any new session sees (memory, skills, the tools its assistant has). Nobody is there to answer, so
a worker that asks the user something is told to use its best judgement.

A task with no time is due at 9 in the morning and has until the end of its day to run. A task whose time came while
the dashboard was busy waits `grace_minutes`; past that (or past the day, for an all-day task) the run is recorded as
MISSED and not made up later. A repeating task moves to its next date when it runs; a one-off is `done` when its run
went well, `failed` when it did not. Two dashboards on one workspace do not both run a task: whoever moves `due` on
gets the run. Without a dashboard running nothing runs; `paragon calendar run <id>` runs one by hand.

    paragon calendar                                   # the tasks
    paragon calendar add "Morning mail" "Summarize my unread mail" --on tomorrow --at 8:30
    paragon calendar add "Nightly check" "Check the server" --repeat "daily at 2am"
    paragon calendar run 1                             # run it now, here
    paragon calendar runs 1                            # what it did
    paragon calendar done 1 | undone 1 | pause 1 | resume 1 | rm 1

A DAY is `today`, `tomorrow`, an ISO date (`2026-12-20`), a month day (`dec 20`), a weekday (`friday`, `next friday`)
or `in 3 days`. A REPEAT is a cron expression (`minute hour day-of-month month day-of-week`, local time) or a phrase
`from_text` understands ("daily", "weekdays at 8:30", "every monday at 14:00", "monthly on the 1st at noon"); a
repeating task shows on its next date and moves on when it runs. A repeating task's date and time mirror that next
run, so moving one reschedules it.

Settings (config.yaml `calendar:`): see there. Jobs made under the old Cron page migrate over on first start.
"""
from __future__ import annotations

import argparse
import os
import queue
import re
import sqlite3
import sys
import threading
import time
from datetime import date as _date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import standing, store

DEFAULTS = {"enabled": True, "tick": 20, "grace_minutes": 10, "min_minutes": 5, "timeout_minutes": 60,
            "keep_runs": 30, "max_events": 200}
NAME_CAP, PROMPT_CAP, ANSWER_CAP = 80, 8000, 6000
STALE_SECONDS = 180   # a run whose process has not marked it alive for this long has been lost (a restart, a crash)
NOBODY = ("(this is a scheduled task and nobody is here to answer: use your best judgement; if you really cannot go on "
          "without something from them, finish and say what you need)")
ALL_DAY_HOUR = 9      # a task with no time is due at 9 in the morning, and has until the end of its day
STATUSES = ("scheduled", "off", "running", "done", "failed", "missed")
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
MACROS = {"@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *", "@weekly": "0 0 * * 0",
          "@daily": "0 0 * * *", "@midnight": "0 0 * * *", "@hourly": "0 * * * *"}


def settings(raw: dict | None) -> dict:
    """The settings: `calendar:` in the config, with the old `cron:` section still honoured underneath it
    (a config written for the Cron page keeps working; `max_jobs` is read as `max_events`)."""
    raw = raw or {}
    fresh = raw.get("calendar") or {}
    merged = {**(raw.get("cron") or {}), **fresh}
    if "max_jobs" in merged and "max_events" not in fresh:
        merged["max_events"] = merged.pop("max_jobs")
    return {**DEFAULTS, **merged}


def default_path() -> Path:
    """The store for this process: JEVH_CALENDAR_DB (set by the harness for worker REPLs), else the workspace's."""
    if os.environ.get("JEVH_CALENDAR_DB"):
        return Path(os.environ["JEVH_CALENDAR_DB"])
    from .config import load_config
    return load_config().workspace / "calendar.db"


def worker_env(cfg) -> dict[str, str]:
    """Where the calendar lives, as an environment for a worker's REPL (the harness adds it to each worker's own:
    Harness.tool_env). Without it the `calendar` tool would load the config afresh and write to the default
    workspace's calendar, not the one this harness runs on (a bench's throwaway workspace, a second checkout)."""
    return {"JEVH_CALENDAR_DB": str(cfg.workspace / "calendar.db")}


class CalendarError(ValueError):
    """Something the user can fix: a day that is not one, a task that is not there. Its text is shown as it is."""


# ---------------------------------------------------------------- repeats (a cron expression, as before)

def _field(text: str, lo: int, hi: int, names: list[str] | None, what: str) -> tuple[frozenset[int], bool]:
    """One cron field -> (the values it allows, whether it starts with `*`)."""
    values: set[int] = set()

    def number(s: str) -> int:
        s = s.strip().lower()
        if names and s in names:
            return names.index(s) + (lo if what == "month" else 0)
        if not s.isdigit():
            raise CalendarError(f"{what}: '{s}' is not a number" + (f" or a name ({', '.join(names)})" if names else ""))
        return int(s)

    for part in text.split(","):
        if not part:
            raise CalendarError(f"{what}: an empty entry in '{text}'")
        rng, _, step_s = part.partition("/")
        step = 1
        if step_s:
            if not step_s.isdigit() or int(step_s) < 1:
                raise CalendarError(f"{what}: the step in '{part}' must be a positive number")
            step = int(step_s)
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            x, _, y = rng.partition("-")
            a, b = number(x), number(y)
        else:
            a = number(rng)
            b = hi if step_s else a   # ("5/10" = from 5 to the end, every 10th)
        top = 7 if what == "day of week" else hi
        if not (lo <= a <= top and lo <= b <= top) or a > b:
            raise CalendarError(f"{what}: '{part}' is outside {lo}-{top}")
        values.update(range(a, b + 1, step))
    if what == "day of week" and 7 in values:
        values.discard(7)
        values.add(0)
    return frozenset(values), text.startswith("*")


class RepeatExpr:
    """A parsed repeat expression (a cron expression). Local time, as cron is."""

    def __init__(self, text: str):
        text = " ".join(str(text).split())
        text = MACROS.get(text.lower(), text)
        parts = text.split(" ")
        if len(parts) != 5:
            raise CalendarError(f"'{text}' is not a repeat: a cron expression has five fields (minute hour day-of-month "
                                f"day-of-week), like '30 8 * * 1-5'")
        self.text = text
        self.minutes, _ = _field(parts[0], 0, 59, None, "minute")
        self.hours, _ = _field(parts[1], 0, 23, None, "hour")
        self.doms, self.dom_star = _field(parts[2], 1, 31, None, "day of month")
        self.months, _ = _field(parts[3], 1, 12, MONTHS, "month")
        self.dows, self.dow_star = _field(parts[4], 0, 6, DAYS, "day of week")

    def _day_ok(self, t: datetime) -> bool:
        dom, dow = t.day in self.doms, (t.weekday() + 1) % 7 in self.dows
        return (dom and dow) if (self.dom_star or self.dow_star) else (dom or dow)   # (cron: both given -> either)

    def next_after(self, after: float) -> float:
        """The first minute strictly after `after` (a timestamp) that the expression allows."""
        t = datetime.fromtimestamp(after).replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t + timedelta(days=366 * 8)
        while t < limit:
            if t.month not in self.months:
                t = datetime(t.year + (t.month == 12), t.month % 12 + 1, 1)
            elif not self._day_ok(t):
                t = datetime(t.year, t.month, t.day) + timedelta(days=1)
            elif t.hour not in self.hours:
                t = t.replace(minute=0) + timedelta(hours=1)
            else:
                m = next((m for m in sorted(self.minutes) if m >= t.minute), None)
                if m is None:
                    t = t.replace(minute=0) + timedelta(hours=1)
                    continue
                ts = t.replace(minute=m).timestamp()
                if ts > after:
                    return ts
                t = t.replace(minute=m) + timedelta(minutes=1)   # (a clock change put it back: go on)
        raise CalendarError(f"'{self.text}' never runs (a day that does not exist, like February 30?)")

    def min_gap(self, now: float, samples: int = 5) -> float:
        """The shortest time between two of the next few runs, in seconds."""
        ts, last, gap = now, None, float("inf")
        for _ in range(samples):
            ts = self.next_after(ts)
            if last is not None:
                gap = min(gap, ts - last)
            last = ts
        return gap


def _clock(text: str) -> tuple[int, int]:
    """'9', '9:30', '9am', '9:30 pm', '17:00', 'noon', 'midnight' -> (hour, minute)."""
    s = text.strip().lower().replace(".", "")
    if s == "noon":
        return 12, 0
    if s == "midnight":
        return 0, 0
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s)
    if not m:
        raise CalendarError(f"'{text}' is not a time of day (try 8:30, 9am, 17:00, noon)")
    h, mi, ap = int(m[1]), int(m[2] or 0), m[3]
    if ap:
        if not 1 <= h <= 12:
            raise CalendarError(f"'{text}' is not a time of day")
        h = h % 12 + (12 if ap == "pm" else 0)
    if h > 23 or mi > 59:
        raise CalendarError(f"'{text}' is not a time of day")
    return h, mi


def _day_list(words: str) -> str:
    out = []
    for w in re.split(r"[,\s]+(?:and\s+)?|\s+and\s+", words.strip().lower()):
        if not w:
            continue
        key = w[:3]
        if key not in DAYS or not DAY_NAMES[DAYS.index(key)].lower().startswith(w.rstrip("s")):
            raise CalendarError(f"'{w}' is not a day of the week (use sunday, monday, tuesday, wednesday, "
                                "thursday, friday or saturday, or their first three letters)")
        out.append(str(DAYS.index(key)))
    if not out:
        raise CalendarError("which day of the week?")
    return ",".join(sorted(set(out)))


def from_text(text: str) -> str:
    """A cron expression, or a phrase for one -> the cron expression (checked)."""
    raw = " ".join(str(text or "").split())
    if not raw:
        raise CalendarError("say when: a cron expression like '30 8 * * 1-5' or a phrase like 'weekdays at 8:30'")
    s = raw.lower().rstrip(".")
    if s.startswith("@") or re.fullmatch(r"[\d*/,\-]+ [\d*/,\-]+ [\d*/,\-]+ [\w*/,\-]+ [\w*/,\-]+", raw):
        return RepeatExpr(raw).text
    m = re.fullmatch(r"(?:every|each)\s+(\d+)\s*(?:min(?:ute)?s?|m)", s)
    if m:
        n = int(m[1])
        if n >= 60 and n % 60 == 0:
            return from_text(f"every {n // 60} hours")
        if not 1 <= n <= 59:
            raise CalendarError("every N minutes: N must be 1 to 59 (or a whole number of hours)")
        return RepeatExpr(f"*/{n} * * * *").text
    m = re.fullmatch(r"(?:every|each)\s+(\d+)\s*(?:h|hrs?|hours?)(?:\s+at\s+:?(\d{1,2}))?", s)
    if m:
        n, mi = int(m[1]), int(m[2] or 0)
        if not 1 <= n <= 23:
            raise CalendarError("every N hours: N must be 1 to 23")
        return RepeatExpr(f"{mi} {'*' if n == 1 else f'*/{n}'} * * *").text
    if s in ("hourly", "every hour", "each hour"):
        return "0 * * * *"
    m = re.fullmatch(r"(?:hourly|every hour|each hour) at :?(\d{1,2})", s)
    if m:
        return RepeatExpr(f"{int(m[1])} * * * *").text
    if s in ("daily", "every day", "each day"):
        return "0 9 * * *"   # (no time said: 9 in the morning, as for weekdays and the rest)
    if s in ("nightly", "every night"):
        return "0 0 * * *"
    m = re.fullmatch(r"(?:daily|every day|each day|nightly|every night|every morning|every evening)?\s*at\s+(.+)", s)
    if m:
        h, mi = _clock(m[1])
        return RepeatExpr(f"{mi} {h} * * *").text
    m = re.fullmatch(r"(weekdays?|week days?|weekends?|every weekday|every weekend)(?:\s+at\s+(.+))?", s)
    if m:
        h, mi = _clock(m[2] or "9:00")
        return RepeatExpr(f"{mi} {h} * * {'1-5' if 'weekday' in m[1] or 'week day' in m[1] else '6,0'}").text
    m = re.fullmatch(r"(?:monthly|every month)(?:\s+on(?:\s+the)?\s+(\d{1,2})(?:st|nd|rd|th)?)?(?:\s+at\s+(.+))?", s)
    if m:
        h, mi = _clock(m[2] or "9:00")
        return RepeatExpr(f"{mi} {h} {int(m[1] or 1)} * *").text
    m = re.fullmatch(r"(?:every|each|on)?\s*([a-z, ]+?)(?:\s+(?:at|@)\s+(.+))?", s)
    if m and any(m[1].strip().startswith(d) for d in DAYS):
        dows = _day_list(m[1])
        h, mi = _clock(m[2] or "9:00")
        return RepeatExpr(f"{mi} {h} * * {dows}").text
    raise CalendarError(f"I could not read '{raw}' as a repeat. Use a cron expression ('30 8 * * 1-5') or a phrase like "
                        f"'every 15 minutes', 'daily at 9am', 'weekdays at 8:30', 'every monday at 14:00', 'monthly on the 1st'")


def _hm(h: int, m: int) -> str:
    if m == 0 and h in (0, 12):
        return "midnight" if h == 0 else "noon"
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _one(values: frozenset[int]) -> int | None:
    return next(iter(values)) if len(values) == 1 else None


def describe_repeat(expr: str) -> str:
    """A repeat expression in words, for the page; an unusual one is shown as it is."""
    try:
        e = RepeatExpr(expr)
    except CalendarError:
        return expr
    parts = e.text.split(" ")
    mi, hr, dom, mon, dow = parts
    m, h = _one(e.minutes), _one(e.hours)
    plain_day = dom == "*" and mon == "*"
    if mon == "*" and dom == "*" and dow == "*":
        if mi.startswith("*/") and hr == "*" and mi[2:].isdigit():
            n = int(mi[2:])
            return "every minute" if n == 1 else f"every {n} minutes"
        if mi == "*" and hr == "*":
            return "every minute"
        if m is not None and hr == "*":
            return "every hour" if m == 0 else f"every hour at :{m:02d}"
        if m is not None and hr.startswith("*/") and hr[2:].isdigit():
            return f"every {int(hr[2:])} hours" + (f" at :{m:02d}" if m else "")
        if m is not None and h is not None:
            return f"every day at {_hm(h, m)}"
    if m is not None and h is not None and plain_day:
        days = sorted(e.dows)
        if days == [1, 2, 3, 4, 5]:
            return f"weekdays at {_hm(h, m)}"
        if days == [0, 6]:
            return f"weekends at {_hm(h, m)}"
        if len(days) < 7:
            names = [DAY_NAMES[d] for d in days]
            return f"every {', '.join(names[:-1]) + ' and ' + names[-1] if len(names) > 1 else names[0]} at {_hm(h, m)}"
    if m is not None and h is not None and mon == "*" and dow == "*" and _one(e.doms) is not None:
        d = _one(e.doms)
        suffix = "th" if 10 <= d % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
        return f"monthly on the {d}{suffix} at {_hm(h, m)}"
    return f"cron {e.text}"


def check_repeat(repeat: str, min_minutes: int = 0, now: float | None = None) -> str:
    """The repeat as a cron expression, or a CalendarError saying what is wrong with it (including: it fires more often
    than `min_minutes`)."""
    text = from_text(repeat)
    e = RepeatExpr(text)
    now = now or time.time()
    e.next_after(now)   # (raises when it never runs)
    if min_minutes and e.min_gap(now) < min_minutes * 60:
        raise CalendarError(f"'{text}' runs more often than every {min_minutes} minutes, the shortest a task may repeat "
                            f"(calendar.min_minutes in config.yaml). A model needs minutes to do a task")
    return text


# ---------------------------------------------------------------- days and times

def _safe_date(y: int, mo: int, d: int) -> _date:
    try:
        return _date(y, mo, d)
    except ValueError:
        raise CalendarError(f"{y}-{mo:02d}-{d:02d} is not a day (February 30?)") from None


def parse_day(text: Any, today: _date | None = None) -> _date:
    """A day as written: `today`, `tomorrow`, `day after tomorrow`, `yesterday`, an ISO date (`2026-12-20`),
    `in 3 days`, a weekday (`friday` = the next one, today when today is that day; `next friday` = the one in next
    week, so a week from today when said on a Friday), or a month day (`dec 20`,
    `december 20th`; a month day already past this year means next year). Empty means today."""
    today = today or _date.today()
    raw = " ".join(str(text if text is not None else "").split()).lower().rstrip(".")
    if not raw or raw in ("today", "tonight", "now"):
        return today
    if raw in ("tomorrow", "tmr", "tom"):
        return today + timedelta(days=1)
    if raw in ("day after tomorrow",):
        return today + timedelta(days=2)
    if raw in ("yesterday",):
        return today - timedelta(days=1)
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", raw)
    if m:
        return _safe_date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(?:in\s+)?(\d{1,3})\s+days?(?:\s+from\s+(?:now|today))?", raw) or \
        re.fullmatch(r"\+(\d{1,3})\s*d(?:ays?)?", raw) or re.fullmatch(r"day\s+(\d{1,3})", raw)
    if m:
        return today + timedelta(days=int(m[1]))
    m = re.fullmatch(r"(next|this|last|coming)?\s*([a-z]+)", raw)
    if m and m[2].rstrip("s") and m[2][:3] in DAYS:
        wd = DAYS.index(m[2][:3])
        if not DAY_NAMES[wd].lower().startswith(m[2].rstrip("s")):
            raise CalendarError(f"'{m[2]}' is not a day of the week")
        cur = (today.weekday() + 1) % 7   # 0 = Sunday, as in a cron expression
        d = today + timedelta(days=(wd - cur) % 7)   # (today when today is that day)
        if m[1] in ("next", "coming"):
            d += timedelta(days=7)   # ("next friday" = next week's Friday, whenever it is said)
        elif m[1] == "last":
            d = today - timedelta(days=(cur - wd) % 7 or 7)
        return d
    m = re.fullmatch(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?", raw)
    if m:
        mo, d = MONTHS.index(m[1]) + 1, int(m[2])
        out = _safe_date(int(m[3]) if m[3] else today.year, mo, d)
        if not m[3] and out < today:
            out = _safe_date(out.year + 1, mo, d)   # (jan 5 said in December: next year's)
        return out
    m = re.fullmatch(r"(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?", raw)
    if m:
        d, mo = int(m[1]), MONTHS.index(m[2]) + 1
        out = _safe_date(today.year, mo, d)
        if out < today:
            out = _safe_date(today.year + 1, mo, d)
        return out
    raise CalendarError(f"I could not read '{text}' as a day. Use today, tomorrow, a date (2026-12-20), a weekday "
                        f"(friday, next friday) or a month day (dec 20)")


def parse_time(text: Any) -> str:
    """'8:30', '9am', 'noon', '17:00' -> 'HH:MM'; empty, 'none' or 'all day' -> '' (an all-day task)."""
    s = " ".join(str(text if text is not None else "").split()).lower()
    if not s or s in ("none", "all day", "allday", "-", "anytime"):
        return ""
    h, m = _clock(s)
    return f"{h:02d}:{m:02d}"


def _due_ts(d: _date, time_str: str) -> float:
    """The timestamp an event with this day and time is due at: its time, or 9 in the morning for an all-day task."""
    if time_str:
        h, m = (int(x) for x in time_str.split(":"))
        return datetime(d.year, d.month, d.day, h, m).timestamp()
    return datetime(d.year, d.month, d.day, ALL_DAY_HOUR, 0).timestamp()


def day_phrase(d: _date, today: _date | None = None) -> str:
    """'Sunday Dec 20' (', 2027' when it is not this year)."""
    today = today or _date.today()
    s = f"{DAY_NAMES[(d.weekday() + 1) % 7]} {d.strftime('%b')} {d.day}"   # (weekday(): Monday is 0; DAY_NAMES: Sunday is 0)
    return s if d.year == today.year else f"{s}, {d.year}"


def event_human(ev: dict, today: _date | None = None) -> str:
    """An event in words: 'Sunday Dec 20 at 8:30 AM', 'Sunday Dec 20, all day', 'Sunday Dec 20, repeats weekdays at 8:30 AM'."""
    d = _date.fromisoformat(ev["date"])
    when = day_phrase(d, today)
    if ev.get("recur"):
        return f"{when}, repeats {describe_repeat(ev['recur'])}"
    if ev.get("time"):
        h, m = (int(x) for x in ev["time"].split(":"))
        return f"{when} at {_hm(h, m)}"
    return f"{when}, all day"


def next_due(on: Any, at: Any, repeat: Any, min_minutes: int = 0, now: float | None = None) -> dict:
    """What a day, time and repeat would schedule: {date, time, repeat, due, human}. What `add` and `update` do, and
    what the page's check shows as the form is typed. Repeat is checked against `min_minutes`."""
    now = now or time.time()
    rep = check_repeat(repeat, min_minutes, now) if str(repeat or "").strip() else ""
    if rep:
        due = RepeatExpr(rep).next_after(now)
        date_s, time_s = _ymdhm(due)
    else:
        d = parse_day(on, datetime.fromtimestamp(now).date())
        time_s = parse_time(at)
        date_s, due = d.isoformat(), _due_ts(d, time_s)
    return {"date": date_s, "time": time_s, "repeat": rep, "due": due,
            "human": event_human({"date": date_s, "time": time_s, "recur": rep})}


def ago(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return ""
    d = max(0, (now or time.time()) - ts)
    for n, u in ((86400, "d"), (3600, "h"), (60, "m")):
        if d >= n:
            return f"{int(d // n)}{u} ago"
    return "just now"


# ---------------------------------------------------------------- the store

def _ymdhm(ts: float) -> tuple[str, str]:
    """A timestamp -> ('YYYY-MM-DD', 'HH:MM') in local time."""
    d = datetime.fromtimestamp(ts)
    return d.strftime("%Y-%m-%d"), f"{d.hour:02d}:{d.minute:02d}"


class Calendar:
    """The tasks and their runs, in SQLite (safe across threads and across processes)."""

    def __init__(self, path: Path, cfg: dict | None = None, cron_db: Path | str | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self._lock = threading.RLock()
        self.db = store.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, prompt TEXT,
                date TEXT, time TEXT DEFAULT '', recur TEXT DEFAULT '', persona TEXT DEFAULT '',
                status TEXT DEFAULT 'scheduled', created REAL, updated REAL, due REAL);
            CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, trigger TEXT, due REAL,
                started REAL, finished REAL, status TEXT, session TEXT DEFAULT '', answer TEXT DEFAULT '',
                error TEXT DEFAULT '', seconds REAL DEFAULT 0, seen INTEGER DEFAULT 0, beat REAL);
            CREATE INDEX IF NOT EXISTS runs_event ON runs(event_id, id);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value INTEGER);
            INSERT OR IGNORE INTO meta VALUES('rev', 0);
        """)
        self.db.commit()
        if cron_db:
            self.migrate_from_cron(Path(cron_db))

    # -- plumbing ----------------------------------------------------------------------------
    def _run(self, sql: str, args=(), touch: bool = True) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            if touch:
                self.db.execute("UPDATE meta SET value=value+1 WHERE key='rev'")
            self.db.commit()
            return cur

    def _all(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    def rev(self) -> int:
        """Goes up on every change, by any process: a page that holds the last one knows nothing changed."""
        return self._all("SELECT value FROM meta WHERE key='rev'")[0][0]

    def close(self) -> None:
        with self._lock:
            self.db.close()

    # -- events --------------------------------------------------------------------------------
    @staticmethod
    def _ev(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["persona"] = d["persona"] or None
        d["human"] = event_human(d)
        d["repeat_human"] = describe_repeat(d["recur"]) if d["recur"] else ""
        return d

    def _fields(self, name: Any, prompt: Any, on: Any, at: Any, repeat: Any, now: float) -> tuple[str, str, str]:
        name, prompt = " ".join(str(name or "").split()), str(prompt or "").strip()
        if not name:
            raise CalendarError("give the task a title")
        if not prompt:
            raise CalendarError("say what the assistant should do")
        if len(name) > NAME_CAP:
            raise CalendarError(f"the title is longer than {NAME_CAP} characters")
        if len(prompt) > PROMPT_CAP:
            raise CalendarError(f"the request is longer than {PROMPT_CAP} characters")
        rep = check_repeat(repeat, int(self.cfg["min_minutes"]), now) if str(repeat or "").strip() else ""
        return name, prompt, rep

    def add(self, name: str, prompt: str, on: Any = "", at: Any = "", repeat: str = "", *, persona: str | None = None,
            now: float | None = None) -> dict:
        """A task on a day (`on`, `at`; empty day = today, empty time = all day) that may `repeat`."""
        now = now or time.time()
        name, prompt, rep = self._fields(name, prompt, on, at, repeat, now)
        if self._all("SELECT COUNT(*) FROM events")[0][0] >= int(self.cfg["max_events"]):
            raise CalendarError(f"there are already {self.cfg['max_events']} tasks (calendar.max_events in config.yaml): "
                                f"remove one first")
        if rep:
            due = RepeatExpr(rep).next_after(now)   # (a repeating task's day and time mirror its next run)
            date_s, time_s = _ymdhm(due)
        else:
            d = parse_day(on, datetime.fromtimestamp(now).date())
            time_s = parse_time(at)
            date_s, due = d.isoformat(), _due_ts(d, time_s)
        cur = self._run("INSERT INTO events(name, prompt, date, time, recur, persona, status, created, updated, due) "
                        "VALUES (?,?,?,?,?,?,'scheduled',?,?,?)",
                        (name, prompt, date_s, time_s, rep, persona or "", now, now, due))
        return self.event(cur.lastrowid)

    def event(self, eid: int) -> dict | None:
        rows = self._all("SELECT * FROM events WHERE id=?", (eid,))
        return self._ev(rows[0]) if rows else None

    def need(self, eid: int) -> dict:
        e = self.event(eid)
        if e is None:
            ids = ", ".join(str(x["id"]) for x in self.events()[:30])
            raise CalendarError(f"no task {eid}" + (f"; the tasks are: {ids} (calendar.list() shows them)" if ids else
                                                    " (the calendar is empty)"))
        return e

    def events(self) -> list[dict]:
        """Every task, with whether it is running (or waiting to), and how its last run went."""
        out = []
        busy = {r["event_id"] for r in self._all("SELECT DISTINCT event_id FROM runs WHERE status IN ('queued','running')")}
        for r in self._all("SELECT * FROM events ORDER BY date, time, id"):
            e = self._ev(r)
            e["running"] = e["id"] in busy
            last = self._all("SELECT id, status, due, started, finished, seconds, session, error, seen FROM runs "
                             "WHERE event_id=? AND status NOT IN ('queued','running') ORDER BY id DESC LIMIT 1", (e["id"],))
            e["last"] = dict(last[0]) if last else None
            e["unseen"] = self._all("SELECT COUNT(*) FROM runs WHERE event_id=? AND seen=0 AND status IN "
                                    "('ok','error','interrupted')", (e["id"],))[0][0]
            out.append(e)
        return out

    def update(self, eid: int, *, name: Any = None, prompt: Any = None, on: Any = None, at: Any = None,
               repeat: Any = None, persona: Any = "keep", status: Any = None, now: float | None = None) -> dict:
        """Change a task. Giving a day, time or repeat (even the same one) reschedules it: a repeating task moves to
        its next run, a one-off to that day and time. `status` sets done / off / scheduled on its own."""
        now = now or time.time()
        e = self.need(eid)
        name, prompt, rep = self._fields(e["name"] if name is None else name, e["prompt"] if prompt is None else prompt,
                                         e["date"] if on is None else on, e["time"] if at is None else at,
                                         e["recur"] if repeat is None else repeat, now)
        persona = e["persona"] if persona == "keep" else (persona or None)
        if on is not None or at is not None or repeat is not None or rep != e["recur"]:
            if rep:
                due = RepeatExpr(rep).next_after(now)
                date_s, time_s = _ymdhm(due)
            else:
                d = parse_day(e["date"] if on is None else on, datetime.fromtimestamp(now).date())
                time_s = parse_time(e["time"] if at is None else at)
                date_s, due = d.isoformat(), _due_ts(d, time_s)
            new = "scheduled"
        else:
            date_s, time_s, due, new = e["date"], e["time"], e["due"], e["status"]
        if status is not None and status != e["status"]:
            new = str(status)
            if new not in STATUSES or new == "running":
                raise CalendarError(f"'{status}' is not a status a task can be set to (scheduled, off, done, failed, missed)")
            if new in ("done", "off"):
                due = None
            elif new == "scheduled" and due is None:
                if rep:
                    due = RepeatExpr(rep).next_after(now)
                else:
                    own = _due_ts(_date.fromisoformat(e["date"]), e["time"])
                    due = own if own > now else now   # (a past day: do it as soon as the dashboard can)
        self._run("UPDATE events SET name=?, prompt=?, date=?, time=?, recur=?, persona=?, status=?, due=?, updated=? WHERE id=?",
                  (name, prompt, date_s, time_s, rep, persona or "", new, due, now, eid))
        return self.need(eid)

    def set_status(self, eid: int, status: str, now: float | None = None) -> None:
        self._run("UPDATE events SET status=?, updated=? WHERE id=?", (status, now or time.time(), eid))

    def delete(self, eid: int) -> bool:
        with self._lock:
            if not self.db.execute("DELETE FROM events WHERE id=?", (eid,)).rowcount:
                return False
            self.db.execute("DELETE FROM runs WHERE event_id=?", (eid,))
            self.db.execute("UPDATE meta SET value=value+1 WHERE key='rev'")
            self.db.commit()
        return True

    # -- what is due -------------------------------------------------------------------------
    def due(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        return [self._ev(r) for r in self._all(
            "SELECT * FROM events WHERE status='scheduled' AND due IS NOT NULL AND due<=? ORDER BY due, id", (now,))]

    def claim(self, ev: dict, now: float | None = None) -> tuple[int, float | None] | None:
        """Take a due task for this process: a repeating one moves to its next run, a one-off to no next run (its run
        is on its way). -> (event id, new due) for the one process that did it, else None."""
        now = now or time.time()
        if ev["recur"]:
            nxt = RepeatExpr(ev["recur"]).next_after(now)
            date_s, time_s = _ymdhm(nxt)
            cur = self._run("UPDATE events SET due=?, date=?, time=?, status='scheduled', updated=? "
                            "WHERE id=? AND status='scheduled' AND due=?",
                            (nxt, date_s, time_s, now, ev["id"], ev["due"]))
            return (ev["id"], nxt) if cur.rowcount == 1 else None
        cur = self._run("UPDATE events SET due=NULL, status='running', updated=? WHERE id=? AND status='scheduled' AND due=?",
                        (now, ev["id"], ev["due"]))
        return (ev["id"], None) if cur.rowcount == 1 else None

    def complete(self, eid: int, trigger: str, run_status: str, now: float | None = None) -> None:
        """Settle a task after its run ended: a repeating task goes on with its next run; a one-off is done when the
        run went well and failed when it did not. A run by hand leaves a repeating task's status alone."""
        e = self.event(eid)
        if e is None:
            return   # deleted while it ran
        if e["recur"]:
            if trigger != "manual":
                self.set_status(eid, "scheduled", now)
        elif trigger == "manual" and run_status == "cancelled":
            pass   # (stopped by hand before it did anything: keep the task as it was)
        elif run_status == "ok":
            self._run("UPDATE events SET status='done', due=NULL, updated=? WHERE id=?", (now or time.time(), eid))
        else:
            self._run("UPDATE events SET status='failed', due=NULL, updated=? WHERE id=?", (now or time.time(), eid))

    # -- runs --------------------------------------------------------------------------------
    @staticmethod
    def _runrow(r: sqlite3.Row) -> dict:
        d = dict(r)
        d.pop("beat", None)
        return d

    def add_run(self, event_id: int, status: str, *, trigger: str = "schedule", due: float | None = None, error: str = "",
                now: float | None = None) -> int:
        now = now or time.time()
        finished = now if status not in ("queued", "running") else None
        cur = self._run("INSERT INTO runs(event_id, trigger, due, started, finished, status, error, beat, seen) VALUES (?,?,?,?,?,?,?,?,?)",
                        (event_id, trigger, due or now, now if status == "running" else None, finished, status, error, now,
                         0 if status in ("queued", "running") else int(status in ("missed", "skipped"))))
        self._trim(event_id)
        return cur.lastrowid

    def _trim(self, event_id: int) -> None:
        keep = int(self.cfg["keep_runs"])
        self._run("DELETE FROM runs WHERE event_id=? AND status NOT IN ('queued','running') AND id NOT IN "
                  "(SELECT id FROM runs WHERE event_id=? AND status NOT IN ('queued','running') ORDER BY id DESC LIMIT ?)",
                  (event_id, event_id, keep), touch=False)

    def start_run(self, run_id: int, now: float | None = None) -> None:
        now = now or time.time()
        self._run("UPDATE runs SET status='running', started=?, beat=? WHERE id=? AND status='queued'", (now, now, run_id))

    def set_session(self, run_id: int, session: str) -> None:
        self._run("UPDATE runs SET session=? WHERE id=?", (session, run_id))

    def finish_run(self, run_id: int, status: str, answer: str = "", error: str = "", session: str | None = None,
                   now: float | None = None) -> None:
        now = now or time.time()
        with self._lock:
            row = self.db.execute("SELECT started FROM runs WHERE id=?", (run_id,)).fetchone()
        started = (row["started"] if row else None) or now
        self._run("UPDATE runs SET status=?, finished=?, seconds=?, answer=?, error=?, session=COALESCE(?, session) WHERE id=?",
                  (status, now, max(0.0, now - started), answer[:ANSWER_CAP], error[:1000], session, run_id))

    def beat(self, run_ids: list[int], now: float | None = None) -> None:
        if run_ids:
            now = now or time.time()
            with self._lock:
                self.db.executemany("UPDATE runs SET beat=? WHERE id=?", [(now, i) for i in run_ids])
                self.db.commit()

    def reap(self, now: float | None = None) -> int:
        """Runs nothing is alive to finish (their dashboard was closed or crashed) are ended as `interrupted`."""
        now = now or time.time()
        n = self._run("UPDATE runs SET status='interrupted', finished=?, error='the dashboard stopped before it finished' "
                      "WHERE status IN ('queued','running') AND beat<?", (now, now - STALE_SECONDS), touch=False).rowcount
        if n:
            self._run("UPDATE meta SET value=value+1 WHERE key='rev'", touch=False)
        return n

    def reap_orphans(self, now: float | None = None) -> int:
        """One-off tasks left `running` with no run going: their dashboard died between claiming the task and the run
        ending. They are `failed`, with the interrupted run to show why."""
        now = now or time.time()
        n = self._run("UPDATE events SET status='failed', updated=? WHERE status='running' AND id NOT IN "
                      "(SELECT event_id FROM runs WHERE status IN ('queued','running'))", (now,), touch=False).rowcount
        if n:
            self._run("UPDATE meta SET value=value+1 WHERE key='rev'", touch=False)
        return n

    def run(self, run_id: int) -> dict | None:
        rows = self._all("SELECT * FROM runs WHERE id=?", (run_id,))
        return self._runrow(rows[0]) if rows else None

    def runs(self, event_id: int, limit: int = 20) -> list[dict]:
        return [self._runrow(r) for r in self._all("SELECT * FROM runs WHERE event_id=? ORDER BY id DESC LIMIT ?", (event_id, limit))]

    def active(self, event_id: int) -> bool:
        return bool(self._all("SELECT 1 FROM runs WHERE event_id=? AND status IN ('queued','running') LIMIT 1", (event_id,)))

    def running(self) -> int:
        """How many runs are going now (a restart waits for them)."""
        return self._all("SELECT COUNT(*) FROM runs WHERE status='running'")[0][0]

    def mark_seen(self, event_id: int | None = None) -> None:
        self._run("UPDATE runs SET seen=1 WHERE seen=0" + (" AND event_id=?" if event_id else ""), (event_id,) if event_id else ())

    def unseen(self) -> int:
        return self._all("SELECT COUNT(*) FROM runs WHERE seen=0 AND status IN ('ok','error','interrupted')")[0][0]

    # -- the old cron jobs ---------------------------------------------------------------------
    def migrate_from_cron(self, cron_db: Path) -> None:
        """The Cron page's jobs become repeating tasks (its runs come with them). Once, when cron.db has jobs to bring."""
        if self._all("SELECT value FROM meta WHERE key='cron_migrated'"):
            return
        if not cron_db.exists():
            self._run("INSERT OR REPLACE INTO meta VALUES('cron_migrated', 1)", touch=False)
            return
        src = sqlite3.connect(f"file:{cron_db}?mode=ro", uri=True, timeout=30)
        src.row_factory = sqlite3.Row
        now = time.time()
        try:
            with self._lock:
                for j in src.execute("SELECT * FROM jobs ORDER BY id"):
                    recur, ts = j["schedule"], j["next_run"]
                    if ts is None and j["enabled"]:
                        try:
                            ts = RepeatExpr(recur).next_after(now)
                        except CalendarError:
                            ts = None
                    if ts is not None:
                        date_s, time_s = _ymdhm(ts)
                        status = "scheduled"
                    else:
                        date_s, time_s, status = _ymdhm(now)[0], "", "off"
                    cur = self.db.execute("INSERT INTO events(name, prompt, date, time, recur, persona, status, created, "
                                          "updated, due) VALUES (?,?,?,?,?,?,?, ?,?,?)",
                                          (j["name"], j["prompt"], date_s, time_s, recur, j["persona"], status,
                                           j["created"], now, ts if status == "scheduled" else None))
                    for r in src.execute("SELECT * FROM runs WHERE job_id=? ORDER BY id", (j["id"],)):
                        self.db.execute("INSERT INTO runs(event_id, trigger, due, started, finished, status, session, answer, "
                                        "error, seconds, seen, beat) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                        (cur.lastrowid, r["trigger"], r["due"], r["started"], r["finished"], r["status"],
                                         r["session"], r["answer"], r["error"], r["seconds"], r["seen"], r["beat"]))
                self.db.execute("INSERT OR REPLACE INTO meta VALUES('cron_migrated', 1)")
                self.db.execute("UPDATE meta SET value=value+1 WHERE key='rev'")
                self.db.commit()
        finally:
            src.close()


# ---------------------------------------------------------------- running a task

def run_event(ev: dict, make_harness: Callable[[Callable[[str, dict], None]], Any], cancel: threading.Event,
              timeout: float = 3600.0, on_session: Callable[[str], None] | None = None) -> dict:
    """Do one task on a harness of its own: -> {status, answer, error, session}. `make_harness(on_event)` builds it (a
    fresh session). Never raises."""
    holder: dict[str, Any] = {}
    timed_out = threading.Event()

    def on_event(kind: str, data: dict) -> None:
        if kind == "question" and holder.get("h") is not None:   # nobody to ask: carry on
            try:
                # (a location request has its own "no": this text would read as a place the user typed)
                holder["h"].answer(data["question"]["id"], data["question"]["options"][0]
                                   if data["question"].get("kind") == "location" else NOBODY + standing.block())
            except Exception:  # noqa: BLE001
                pass
    if ev.get("prompt", "").lstrip().startswith("/studio run"):   # a studio booking (jevh/studio.py): the job runs for its time
        try:
            from . import studio
            first = make_harness(on_event)
            ws = Path(first.cfg.workspace)
            if on_session:
                on_session(first.session)
            spare = [first]
            out = studio.from_calendar(ev["prompt"], ws, lambda: spare.pop() if spare else make_harness(on_event),
                                       cal=Calendar(ws / "calendar.db"), cancel=cancel,
                                       critic=studio.make_critic(first.cfg) if hasattr(first.cfg, "personas_dirs") else None)
            return {**out, "session": first.session}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "answer": "", "error": f"studio: {type(e).__name__}: {e}", "session": ""}
    try:
        h = holder["h"] = make_harness(on_event)
        if on_session:
            on_session(h.session)

        def stop(why: threading.Event | None = None) -> None:
            if why is not None:
                why.set()
            h.cancel()
        timer = threading.Timer(timeout, stop, (timed_out,))
        timer.daemon = True
        timer.start()
        done = threading.Event()

        def watch() -> None:   # the Stop button
            while not done.is_set():
                if cancel.wait(0.5):
                    h.cancel()
                    return
        threading.Thread(target=watch, name="cal-stop", daemon=True).start()
        try:
            r = h.turn(ev["prompt"] + standing.block(), force=ev.get("persona") or None)
        finally:
            timer.cancel()
            done.set()
        lead = r.tasks[0] if r.tasks else None
        if timed_out.is_set():
            return {"status": "error", "answer": r.answer, "session": h.session,
                    "error": f"stopped after {int(timeout // 60)} minutes (calendar.timeout_minutes)"}
        if r.cancelled:
            return {"status": "cancelled", "answer": r.answer, "session": h.session, "error": ""}
        if lead is not None and lead.status in ("failed", "rejected"):
            return {"status": "error", "answer": r.answer, "session": h.session, "error": "the assistant could not do it"}
        return {"status": "ok", "answer": r.answer, "session": h.session, "error": ""}
    except Exception as e:  # noqa: BLE001 - a task that cannot run is a failed run, never a dead timer
        h = holder.get("h")
        return {"status": "error", "answer": "", "session": getattr(h, "session", "") or "", "error": f"{type(e).__name__}: {e}"}
    finally:
        # the task's harness goes out of scope as it ends: close it, or the MCP servers it started for this
        # one run stay running, one set per task ever run
        ev_h = holder.get("h")
        if ev_h is not None:
            try:
                ev_h.close()
            except Exception:  # noqa: BLE001
                pass


class Runner:
    """Starts the tasks whose time has come, every `tick` seconds, on a thread of its own, and runs them one at a time.
    `execute(ev, cancel, on_session) -> {status, answer, error, session}` does a task (the dashboard gives `run_event`);
    `ready()` says whether now is a good time (no turn of the user's is running); `on_change()` is called when a run
    started or ended, `on_done(ev, run)` when one ended."""

    def __init__(self, cal: Calendar, execute: Callable[..., dict], ready: Callable[[], bool] | None = None,
                 on_change: Callable[[], None] | None = None, on_done: Callable[[dict, dict], None] | None = None,
                 tick: float | None = None):
        self.cal, self.execute, self.ready, self.on_change, self.on_done = cal, execute, ready, on_change, on_done
        self.tick = float(tick if tick is not None else cal.cfg["tick"])
        self.grace = float(cal.cfg["grace_minutes"]) * 60
        self.timeout = float(cal.cfg["timeout_minutes"]) * 60
        self._q: queue.Queue = queue.Queue()
        self._mine: dict[int, tuple[int, threading.Event]] = {}   # event id -> (run id, its Stop)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None

    # -- deciding ----------------------------------------------------------------------------
    def grace_for(self, ev: dict) -> float:
        """How long a due task may wait: `grace_minutes` for a timed one, until the end of its day for an all-day one."""
        if ev["time"]:
            return self.grace
        if not ev["due"]:
            return self.grace
        end = datetime.fromtimestamp(ev["due"]).replace(hour=23, minute=59, second=59).timestamp()
        return max(self.grace, end - ev["due"])

    def once(self, now: float | None = None) -> list[int]:
        """One check: the run ids of the tasks queued by it. (Missed and skipped runs are recorded too.)"""
        now = now or time.time()
        changed = bool(self.cal.reap(now)) or bool(self.cal.reap_orphans(now))
        with self._lock:
            self.cal.beat([rid for rid, _ in self._mine.values()], now)
        queued = []
        for ev in self.cal.due(now):
            late = now - ev["due"]
            grace = self.grace_for(ev)
            if late <= grace and self.ready is not None and not self.ready():
                continue   # the user is in the middle of something: try again at the next tick (until it is too late)
            claimed = self.cal.claim(ev, now)
            if claimed is None:
                continue   # another dashboard on this workspace has it
            changed = True
            eid = claimed[0]
            if late > grace:
                self.cal.add_run(eid, "missed", due=ev["due"], now=now,
                                 error=(f"it was due {ago(ev['due'], now)}; the dashboard was off or busy until past the "
                                        f"{int(self.grace // 60)} minutes calendar.grace_minutes allows" if ev["time"] else
                                        f"the day {ev['date']} ended before the dashboard got to it"))
                if not ev["recur"]:
                    self.cal.set_status(eid, "missed", now)
            elif self.cal.active(eid):
                self.cal.add_run(eid, "skipped", due=ev["due"], now=now, error="the run before it was still going")
            else:
                queued.append(self._queue(ev, "schedule", ev["due"], now))
        if changed and self.on_change:
            self.on_change()
        return queued

    def run_now(self, eid: int) -> int:
        """Queue a run by hand; the task's day and repeat are left as they are. A one-off that runs well by hand is
        done (it does not run again on its day); a repeating task keeps its repeats. Raises CalendarError when it is
        already running."""
        ev = self.cal.need(eid)
        if self.cal.active(eid):
            raise CalendarError(f"'{ev['name']}' is already running")
        rid = self._queue(ev, "manual", None, time.time())
        if self.on_change:
            self.on_change()
        return rid

    def stop_run(self, eid: int) -> bool:
        with self._lock:
            mine = self._mine.get(eid)
        if mine:
            mine[1].set()
            return True
        return False

    def _queue(self, ev: dict, trigger: str, due: float | None, now: float) -> int:
        rid = self.cal.add_run(ev["id"], "queued", trigger=trigger, due=due, now=now)
        with self._lock:
            self._mine[ev["id"]] = (rid, threading.Event())
        self._q.put((ev["id"], rid, trigger))
        self._ensure_worker()
        return rid

    # -- doing -------------------------------------------------------------------------------
    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker and self._worker.is_alive():
                return
            self._stop.clear()
            self._worker = threading.Thread(target=self._work, name="calendar-worker", daemon=True)
            self._worker.start()

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                eid, rid, trigger = self._q.get(timeout=1.0)
            except queue.Empty:
                continue
            with self._lock:
                cancel = self._mine.get(eid, (rid, threading.Event()))[1]
            ev = self.cal.event(eid)
            if ev is None or cancel.is_set():   # deleted, or stopped, while it waited
                self.cal.finish_run(rid, "cancelled", error="stopped before it started" if ev else "the task was deleted")
            else:
                self.cal.start_run(rid)
                if self.on_change:
                    self.on_change()
                try:
                    out = self.execute(ev, cancel, lambda s, rid=rid: self.cal.set_session(rid, s))
                except Exception as e:  # noqa: BLE001
                    out = {"status": "error", "answer": "", "error": f"{type(e).__name__}: {e}", "session": ""}
                self.cal.finish_run(rid, out.get("status") or "error", out.get("answer") or "", out.get("error") or "",
                                    out.get("session") or None)
            self.cal.complete(eid, trigger, self.cal.run(rid)["status"] if self.cal.run(rid) else "error")
            with self._lock:
                if self._mine.get(eid, (None,))[0] == rid:
                    del self._mine[eid]
            run = self.cal.run(rid) or {}
            if self.on_change:
                self.on_change()
            if self.on_done and ev is not None and run.get("status") != "cancelled":
                try:
                    self.on_done(ev, run)
                except Exception:  # noqa: BLE001
                    pass

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.once()
                except Exception:  # noqa: BLE001 - never let the timer die
                    pass
                self._stop.wait(self.tick)
        self._thread = threading.Thread(target=loop, name="calendar", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            for _, ev in self._mine.values():
                ev.set()


# ---------------------------------------------------------------- the command line

def _line(e: dict) -> str:
    return f"task {e['id']}: {e['name']} - {e['human']} ({e['status']})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="paragon calendar", description="tasks the assistant does on a day")
    sub = ap.add_subparsers(dest="cmd")
    add = sub.add_parser("add", help="add a task")
    add.add_argument("name")
    add.add_argument("prompt", help="what the assistant should do")
    add.add_argument("--on", default="", help="the day: today, tomorrow, 2026-12-20, dec 20, friday, next friday, in 3 days")
    add.add_argument("--at", default="", help="the time (8:30, 9am, 17:00); empty: all day, due at 9 in the morning")
    add.add_argument("--repeat", "-r", default="", help="repeats: 'daily', 'weekdays at 8:30', '30 8 * * 1-5'")
    add.add_argument("--as", dest="persona", default=None, help="pin the task to one assistant (default: Jev routes it)")
    for name, helptext in (("rm", "remove a task and its runs"), ("pause", "keep a task from running until resumed"),
                           ("resume", "turn a paused task back on"), ("done", "mark a task done"),
                           ("undone", "put a done task back on the calendar"), ("run", "run a task now, here, and print the answer"),
                           ("runs", "what a task's runs did")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("id", type=int)
    args = ap.parse_args(argv)
    from .config import load_config
    cfg = load_config()
    cal = Calendar(cfg.workspace / "calendar.db", settings(cfg.raw), cron_db=cfg.workspace / "cron.db")
    try:
        if args.cmd in (None, "list"):
            rows = cal.events()
            print("\n".join(_line(e) for e in rows) if rows else
                  "nothing on the calendar yet (paragon calendar add ..., the dashboard's Calendar page, or ask an assistant)")
        elif args.cmd == "add":
            e = cal.add(args.name, args.prompt, args.on, args.at, args.repeat, persona=args.persona)
            print(f"task {e['id']}: {e['name']} - {e['human']}")
        elif args.cmd == "rm":
            print("removed" if cal.delete(args.id) else f"no task {args.id}")
        elif args.cmd in ("pause", "resume", "done", "undone"):
            status = {"pause": "off", "resume": "scheduled", "done": "done", "undone": "scheduled"}[args.cmd]
            e = cal.update(args.id, status=status)
            print(_line(e))
        elif args.cmd == "runs":
            cal.need(args.id)
            for r in cal.runs(args.id):
                when = datetime.fromtimestamp(r["started"] or r["due"] or 0)
                print(f"{r['id']:>4}  {when:%a %d %b %H:%M}  {r['status']:<11} {r['seconds']:>5.0f}s  {r['session']}  {(r['error'] or r['answer'] or '')[:80]!r}")
        elif args.cmd == "run":
            from .orchestrator import Harness
            ev = cal.need(args.id)
            rid = cal.add_run(ev["id"], "running", trigger="manual")
            out = run_event(ev, lambda on_event: Harness(cfg, on_event=on_event), threading.Event(),
                            float(cfg.raw.get("calendar", {}).get("timeout_minutes", DEFAULTS["timeout_minutes"])) * 60)
            cal.finish_run(rid, out["status"], out["answer"], out["error"], out["session"] or None)
            print(out["answer"] or out["error"])
            return 0 if out["status"] == "ok" else 1
    except CalendarError as e:
        print(f"paragon calendar: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
