"""Your own calendar: tasks you (or the user, or another session) put on a day, each run as a turn of its own when
the day comes. Pre-imported as `calendar`. Use it whenever a task belongs to a day rather than to this conversation:
the user asks "tomorrow, ...", "on the 20th, ...", "every weekday, ..." - or you want to schedule something for
yourself ("renew the domain on the 22nd", "check the server nightly"). It is the same calendar as the dashboard's
Calendar page and `paragon calendar`; the dashboard runs the tasks while it is open.

    calendar.upcoming(7)                                   # what is on in the next 7 days
    calendar.add("Morning mail", "Summarize my unread mail", on="tomorrow", at="8:30")
    calendar.add("Nightly check", "Check the server is up", repeat="daily at 2am")
    calendar.add("Renew domain", "Renew jev.dev; log the receipt", on="dec 22")   # no time: all day (due 9, runs by day's end)
    calendar.list()                                        # everything, with its status
    calendar.done(3) | calendar.undone(3)                  # mark done / put it back on
    calendar.remove(3); calendar.runs(3)                   # drop it / what its runs did and answered

`on` is a day: today, tomorrow, 2026-12-20, dec 22, friday, next friday, in 3 days. `friday` is the next one, and today
when today is a Friday; `next friday` is the Friday of next week (said on a Friday: a week from today). When the user
named a weekday and it could mean two days, use a date (2026-12-25) instead of guessing.
`at` is a time (8:30, 9am, 17:00); empty means all day. Leave `at` out unless the user gave a time: "in 3 days" is
an all-day task, never 9:00.
READ IT BACK: add() returns `human` ("Friday Dec 25, all day") and `read_back`. Say that day and time to the user in your
answer, and if it is not the day they meant, remove it (calendar.remove(id)) and add it again at once. `repeat` ("daily", "weekdays at 8:30", "30 8 * * 1-5")
makes it a recurring task: it shows on its next date and moves on when it runs. `persona` pins the task to one
assistant; leave it out and Jev routes it as for any request. A task runs in a session of its own with nobody to
answer it: write the request so it can be done unattended, and keep repeats at least a few minutes apart.
"""
from __future__ import annotations

from typing import Any

from jevh import calendar as core
from jevh.calendar import CalendarError  # noqa: F401 - (the worker sees it as calendar.CalendarError)

_cal: core.Calendar | None = None
_known: set[str] | None = None


def _store() -> core.Calendar:
    global _cal
    if _cal is None:
        from jevh.config import load_config
        cfg = load_config()
        path = core.default_path()   # (JEVH_CALENDAR_DB: the harness's own workspace, set for worker REPLs)
        _cal = core.Calendar(path, core.settings(cfg.raw), cron_db=path.parent / "cron.db")
    return _cal


def _short(e: dict) -> dict:
    return {k: e.get(k) for k in ("id", "name", "date", "time", "recur", "repeat_human", "status", "human", "persona", "due")} | \
        {"running": e.get("running", False), "last": (e.get("last") or {}).get("status")}


def _persona(persona: Any) -> str | None:
    pin = str(persona or "").strip() or None
    if pin is None:
        return None
    global _known
    if _known is None:
        from jevh.config import load_config
        from jevh.personas import load_personas
        _known = set(load_personas(load_config().personas_dirs))
    if pin not in _known:
        raise CalendarError(f"no assistant called '{pin}'; on this harness: {', '.join(sorted(_known))}")
    return pin


def upcoming(days: int = 7) -> list[dict]:
    """The tasks on in the next `days` days (and any that are late), soonest first."""
    import time as _t
    end = _t.time() + max(0, int(days)) * 86400
    out = [e for e in _store().events()
           if e["status"] in ("scheduled", "running", "off") and (e["due"] or 0) <= end]
    return [_short(e) for e in sorted(out, key=lambda e: (e["due"] or e["created"], e["id"]))]


def list() -> list[dict]:  # noqa: A001 - (the worker calls calendar.list(), as it reads)
    """Everything on the calendar, soonest first."""
    out = _store().events()
    return [_short(e) for e in sorted(out, key=lambda e: (e["date"], e["time"] or "99", e["id"]))]


def add(name: str, prompt: str, on: Any = "", at: Any = "", repeat: Any = "", persona: Any = None) -> dict:
    """Put a task on a day. -> the task as saved (its id, when it is due, `human` and `read_back`: the day it chose in
    words; tell the user that day, and fix it if it is wrong)."""
    e = _store().add(name, prompt, on, at, repeat, persona=_persona(persona))
    out = _short(e)
    out["read_back"] = (f"Put on {e['human']}" + (f" (you asked for on={on!r}" + (f", at={at!r}" if str(at or "").strip() else "")
                                                   + ")" if str(on or "").strip() else "")
                        + ". Tell the user this day and time; if it is not what they meant, remove it and add it again.")
    if str(repeat or "").strip() and str(at or "").strip():        # a repeat's time wins over `at`; say so instead of hiding it
        try:
            asked = core.parse_time(at)
        except Exception:                                          # (an unreadable `at` is ignored with a repeat anyway - never newly raise here)
            asked = ""
        if asked and asked != e["time"]:
            out["read_back"] += (f" Note: the repeat's time won - the task is saved at {e['time']}, the asked at={at!r}"
                                 f" was not used; put the time in the repeat phrase instead (e.g. 'daily at 5am').")
    return out


def done(eid: int) -> dict:
    """Mark a task done (it stops being scheduled)."""
    return _short(_store().update(int(eid), status="done"))


def undone(eid: int) -> dict:
    """Put a task back on: its day and time if still ahead, else as soon as the dashboard can run it."""
    return _short(_store().update(int(eid), status="scheduled"))


def remove(eid: int) -> bool:
    """Drop a task and its runs."""
    return _store().delete(int(eid))


def _reset() -> None:
    """Drop the cached store (tests point JEVH_CALENDAR_DB at a store of their own)."""
    global _cal, _known
    _cal = _known = None


def runs(eid: int, limit: int = 5) -> list[dict]:
    """What a task's last runs did: status, when, the session, the answer (or the error)."""
    _store().need(int(eid))
    return [{k: r.get(k) for k in ("id", "status", "started", "finished", "seconds", "session", "answer", "error")}
            for r in _store().runs(int(eid), max(1, min(int(limit), 50)))]
