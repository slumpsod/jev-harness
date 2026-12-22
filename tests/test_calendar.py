"""Calendar: days and repeats read and described, tasks stored (one-off and repeating), the runner's decisions (due,
missed, skipped, deferred while you work, claimed by one of two dashboards), a task done by a real Harness with
scripted models, the migration of the old cron jobs, and the dashboard's API. All offline. (Against live models:
evals/bench/calendar.py.)"""
import sqlite3
import threading
import time
from datetime import date, datetime

import pytest

from jevh import calendar
from jevh.calendar import Calendar, CalendarError, RepeatExpr, Runner, parse_day, parse_time
from jevh.jev import Jev
from jevh.orchestrator import Harness

from conftest import FakeSystemOne, ScriptedLLM, noul_ans, py
from test_web import auth, make_client


def at(y, mo, d, h=0, mi=0) -> float:
    return datetime(y, mo, d, h, mi).timestamp()


def stamp(ts) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- days and repeats

PHRASES = [
    ("every 15 minutes", "*/15 * * * *"), ("every 5 min", "*/5 * * * *"), ("hourly", "0 * * * *"), ("every hour", "0 * * * *"),
    ("every 2 hours", "0 */2 * * *"), ("every 120 minutes", "0 */2 * * *"), ("daily at 9am", "0 9 * * *"),
    ("every day at 17:45", "45 17 * * *"), ("at 6:05 pm", "5 18 * * *"), ("daily", "0 9 * * *"), ("nightly", "0 0 * * *"),
    ("weekdays at 8:30", "30 8 * * 1-5"), ("weekdays", "0 9 * * 1-5"), ("weekends at noon", "0 12 * * 6,0"),
    ("every monday at 14:00", "0 14 * * 1"), ("thurs at 6pm", "0 18 * * 4"), ("every monday and wednesday at 9", "0 9 * * 1,3"),
    ("monthly on the 1st at noon", "0 12 1 * *"), ("monthly", "0 9 1 * *"), ("monthly on the 15th", "0 9 15 * *"),
    ("@daily", "0 0 * * *"), ("@hourly", "0 * * * *"), ("30 8 * * 1-5", "30 8 * * 1-5"), ("0 9 * * mon-fri", "0 9 * * mon-fri"),
    ("  Every   Sunday AT 7am ", "0 7 * * 0"),
]


@pytest.mark.parametrize("phrase,expr", PHRASES)
def test_phrases_become_repeat_expressions(phrase, expr):
    assert calendar.from_text(phrase) == expr


@pytest.mark.parametrize("bad", ["", "foo", "61 * * * *", "* 25 * * *", "0 0 30 2 *", "* * * *", "every 0 minutes",
                                 "every 90 minutes", "every 25 hours", "at 25:00", "every blursday at 9", "*/0 * * * *",
                                 "5-1 * * * *", "0 9 * * 8", "0 9 * 13 *"])
def test_what_is_not_a_repeat_is_refused_with_a_reason(bad):
    with pytest.raises(CalendarError) as e:
        calendar.check_repeat(bad)
    assert str(e.value)


def test_repeats_in_words():
    said = {"*/15 * * * *": "every 15 minutes", "0 * * * *": "every hour", "30 * * * *": "every hour at :30",
            "0 */3 * * *": "every 3 hours", "0 9 * * *": "every day at 9:00 AM", "0 0 * * *": "every day at midnight",
            "30 8 * * 1-5": "weekdays at 8:30 AM", "0 10 * * 6,0": "weekends at 10:00 AM", "0 14 * * 1": "every Monday at 2:00 PM",
            "0 9 * * 1,3": "every Monday and Wednesday at 9:00 AM", "0 12 1 * *": "monthly on the 1st at noon",
            "0 9 22 * *": "monthly on the 22nd at 9:00 AM", "5 4 * * sun": "every Sunday at 4:05 AM",
            "0 9 1 1 *": "cron 0 9 1 1 *"}
    for expr, words in said.items():
        assert calendar.describe_repeat(expr) == words, expr
    assert calendar.describe_repeat("nonsense") == "nonsense"


def test_a_repeat_may_not_come_faster_than_the_limit():
    assert calendar.check_repeat("*/5 * * * *", 5) == "*/5 * * * *"
    with pytest.raises(CalendarError, match="more often than every 5 minutes"):
        calendar.check_repeat("*/2 * * * *", 5)
    assert calendar.check_repeat("* * * * *", 0)  # (no limit set)


# Wednesday 2026-12-16, as the tests read days from
WED = date(2026, 12, 16)

DAYS = [("", WED), ("today", WED), ("tomorrow", date(2026, 12, 17)), ("day after tomorrow", date(2026, 12, 18)),
        ("yesterday", date(2026, 12, 15)), ("2026-12-20", date(2026, 12, 20)), ("2027/1/5", date(2027, 1, 5)),
        ("in 3 days", date(2026, 12, 19)), ("+2d", date(2026, 12, 18)),
        ("friday", date(2026, 12, 18)), ("next friday", date(2026, 12, 25)), ("this friday", date(2026, 12, 18)),
        ("last friday", date(2026, 12, 11)), ("wednesday", WED), ("mon", date(2026, 12, 21)),
        ("dec 20", date(2026, 12, 20)), ("december 25th", date(2026, 12, 25)), ("jan 5", date(2027, 1, 5)),
        ("dec 20 2027", date(2027, 12, 20)), ("20 dec", date(2026, 12, 20))]


@pytest.mark.parametrize("text,want", DAYS)
def test_days_are_read(text, want):
    assert parse_day(text, WED) == want


@pytest.mark.parametrize("bad", ["someday", "2026-02-30", "fribuary", "dec 45", "25:00 day"])
def test_a_day_that_is_not_one_is_refused(bad):
    with pytest.raises(CalendarError):
        parse_day(bad, WED)


def test_times_are_read():
    assert parse_time("8:30") == "08:30" and parse_time("9am") == "09:00" and parse_time("17:00") == "17:00"
    assert parse_time("noon") == "12:00" and parse_time("") == "" and parse_time("all day") == ""
    with pytest.raises(CalendarError):
        parse_time("25:00")


def test_a_task_in_words():
    said = [({"date": "2026-12-20", "time": "08:30", "recur": ""}, "Sunday Dec 20 at 8:30 AM"),
            ({"date": "2026-12-20", "time": "", "recur": ""}, "Sunday Dec 20, all day"),
            ({"date": "2026-12-20", "time": "08:30", "recur": "30 8 * * 1-5"}, "Sunday Dec 20, repeats weekdays at 8:30 AM"),
            ({"date": "2027-01-05", "time": "12:00", "recur": ""}, "Tuesday Jan 5, 2027 at noon")]
    for ev, words in said:
        assert calendar.event_human(ev, WED) == words, ev


# ---------------------------------------------------------------- the store

@pytest.fixture
def cal(tmp_path):
    return Calendar(tmp_path / "calendar.db", {"max_events": 3, "keep_runs": 3})


def test_add_change_pause_and_delete_a_task(cal):
    now = at(2026, 10, 19, 7, 0)
    e = cal.add("  Morning   mail ", "Summarize my unread mail", "tomorrow", "8:30", now=now)
    assert (e["name"], e["date"], e["time"], e["human"], e["status"], e["persona"]) == \
        ("Morning mail", "2026-10-20", "08:30", "Tuesday Oct 20 at 8:30 AM", "scheduled", None)
    assert stamp(e["due"]) == "2026-10-20 08:30"

    all_day = cal.add("Laundry", "Do it", "2026-10-21", "", now=now)
    assert all_day["time"] == "" and stamp(all_day["due"]) == "2026-10-21 09:00" and "all day" in all_day["human"]

    rep = cal.add("Nightly", "Check", repeat="daily at 6pm", now=now)
    assert rep["recur"] == "0 18 * * *" and stamp(rep["due"]) == "2026-10-19 18:00" and "repeats every day at 6:00 PM" in rep["human"]

    e = cal.update(e["id"], name="Mail", now=now + 60)                       # a rename keeps its day
    assert e["name"] == "Mail" and stamp(e["due"]) == "2026-10-20 08:30"
    e = cal.update(e["id"], on="2026-10-22", at="9am", now=now + 60)         # a new day reschedules it
    assert stamp(e["due"]) == "2026-10-22 09:00" and e["status"] == "scheduled"
    e = cal.update(e["id"], status="done")
    assert e["status"] == "done" and e["due"] is None
    assert all(x["id"] != e["id"] for x in cal.due(now + 10 ** 7))   # (a done task is never due again)
    e = cal.update(e["id"], status="scheduled", now=at(2026, 10, 21, 8, 0))  # undone: its day is still ahead
    assert e["status"] == "scheduled" and stamp(e["due"]) == "2026-10-22 09:00"
    e = cal.update(e["id"], persona="high_end_dev")
    assert e["persona"] == "high_end_dev"
    assert cal.update(e["id"], persona=None)["persona"] is None

    cal.add_run(e["id"], "ok", now=now)
    assert cal.delete(e["id"]) and cal.event(e["id"]) is None and cal.runs(e["id"]) == []
    assert not cal.delete(e["id"])


def test_a_task_that_cannot_be_saved_says_why(cal):
    for args, msg in [(("", "do it", "", "", ""), "title"), (("n", "  ", "", "", ""), "what the assistant should do"),
                      (("n", "do it", "someday", "", ""), "could not read"),
                      (("n", "do it", "", "", "*/1 * * * *"), "more often"),
                      (("n", "do it", "", "25:00", ""), "not a time"),
                      (("x" * 81, "do it", "", "", ""), "longer than 80")]:
        with pytest.raises(CalendarError, match=msg):
            cal.add(*args)
    for i in range(3):
        cal.add(f"t{i}", "p", "tomorrow")
    with pytest.raises(CalendarError, match="already 3 tasks"):
        cal.add("one more", "p", "tomorrow")
    with pytest.raises(CalendarError, match="no task 99"):
        cal.update(99, name="x")
    assert len(cal.events()) == 3   # nothing half-saved


def test_the_revision_goes_up_on_every_change(cal):
    r0 = cal.rev()
    e = cal.add("a", "p", "tomorrow")
    r1 = cal.rev()
    cal.update(e["id"], name="b")
    cal.add_run(e["id"], "ok")
    assert r0 < r1 < cal.rev()


def test_only_one_dashboard_gets_a_due_task(tmp_path):
    a, b = Calendar(tmp_path / "calendar.db"), Calendar(tmp_path / "calendar.db")   # two dashboards, one workspace
    now = at(2026, 10, 19, 7, 0)
    e = a.add("a", "p", "today", "8am", now=now)
    due = [x for db in (a, b) for x in db.due(at(2026, 10, 19, 8, 1))]
    assert len(due) == 2
    won = [db.claim(x, at(2026, 10, 19, 8, 1)) for db, x in zip((a, b), due)]
    assert won.count(None) == 1 and (e["id"], None) in won
    assert a.event(e["id"])["status"] == "running" and a.event(e["id"])["due"] is None


def test_old_runs_are_trimmed_and_lost_ones_are_ended(cal):
    e = cal.add("a", "p", "tomorrow")
    for _ in range(5):
        cal.add_run(e["id"], "ok")
    assert len(cal.runs(e["id"])) == 3
    r = cal.add_run(e["id"], "running", now=1000.0)
    live = cal.add_run(e["id"], "running", now=1000.0 + calendar.STALE_SECONDS + 5)
    assert cal.reap(now=1000.0 + calendar.STALE_SECONDS + 10) == 1
    assert cal.run(r)["status"] == "interrupted" and cal.run(live)["status"] == "running"


def test_a_task_left_running_with_no_run_is_failed(cal):
    e = cal.add("a", "p", "today", "8am")
    cal.claim(cal.event(e["id"]), e["due"] + 1)
    assert cal.event(e["id"])["status"] == "running"
    assert cal.reap_orphans() == 1 and cal.event(e["id"])["status"] == "failed"


def test_the_unseen_count_is_for_runs_that_did_something(tmp_path):
    cal = Calendar(tmp_path / "calendar.db")
    e = cal.add("a", "p", "tomorrow")
    cal.add_run(e["id"], "ok")
    cal.add_run(e["id"], "error", error="boom")
    cal.add_run(e["id"], "missed")
    cal.add_run(e["id"], "skipped")
    assert cal.unseen() == 2 and cal.events()[0]["unseen"] == 2
    cal.mark_seen(e["id"])
    assert cal.unseen() == 0


# ---------------------------------------------------------------- the old cron jobs come over

def make_cron_db(path, jobs):
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, prompt TEXT, schedule TEXT, persona TEXT DEFAULT '',
            enabled INTEGER DEFAULT 1, created REAL, next_run REAL);
        CREATE TABLE runs(id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, trigger TEXT, due REAL, started REAL,
            finished REAL, status TEXT, session TEXT DEFAULT '', answer TEXT DEFAULT '', error TEXT DEFAULT '',
            seconds REAL DEFAULT 0, seen INTEGER DEFAULT 0, beat REAL);
    """)
    for jid, (name, prompt, sched, persona, enabled, next_run) in jobs.items():
        c.execute("INSERT INTO jobs(id, name, prompt, schedule, persona, enabled, created, next_run) VALUES (?,?,?,?,?,?,?,?)",
                  (jid, name, prompt, sched, persona, enabled, 1.0, next_run))
    c.execute("INSERT INTO runs(job_id, trigger, due, started, finished, status, session, answer, seconds, seen) "
              "VALUES (1, 'schedule', 1.0, 1.0, 2.0, 'ok', '20261215-063000-abcd', 'all quiet', 100, 1)")
    c.commit()
    c.close()


def test_the_old_cron_jobs_migrate_once(tmp_path):
    cron_db = tmp_path / "cron.db"
    ts = at(2026, 12, 16, 6, 30)
    make_cron_db(cron_db, {1: ("Morning brief", "Check Gmail", "30 6 * * *", "daily_assistant", 1, ts),
                           2: ("Paused job", "x", "0 9 * * 1", "", 0, None)})
    cal = Calendar(tmp_path / "calendar.db", {}, cron_db=cron_db)
    evs = {e["name"]: e for e in cal.events()}
    assert set(evs) == {"Morning brief", "Paused job"}
    brief = evs["Morning brief"]
    assert brief["recur"] == "30 6 * * *" and brief["persona"] == "daily_assistant" and brief["status"] == "scheduled"
    assert stamp(brief["due"]) == "2026-12-16 06:30" and brief["last"]["status"] == "ok"
    assert evs["Paused job"]["status"] == "off" and evs["Paused job"]["due"] is None
    cal.close()
    again = Calendar(tmp_path / "calendar.db", {}, cron_db=cron_db)   # (a second start does not migrate twice)
    assert len(again.events()) == 2
    fresh = Calendar(tmp_path / "other.db", {}, cron_db=tmp_path / "no-cron.db")
    assert fresh.events() == []


# ---------------------------------------------------------------- the runner

class Doer:
    """Stands in for a Harness: records the tasks it was given, and answers as told."""

    def __init__(self, status="ok", wait: threading.Event | None = None, boom=None):
        self.status, self.wait, self.boom, self.did = status, wait, boom, []
        self.started = threading.Event()

    def __call__(self, ev, cancel, on_session):
        self.did.append(ev["name"])
        self.started.set()
        if self.wait:
            self.wait.wait(2)
            if cancel.is_set():
                return {"status": "cancelled", "answer": "", "error": "", "session": "20261216-080000-abcd"}
        if self.boom:
            raise self.boom
        return {"status": self.status, "answer": f"did {ev['name']}", "error": "", "session": "20261216-080000-abcd"}


def settle(cal, eid, n=1, timeout=5.0):
    """Wait until task `eid` has `n` finished runs; -> its runs, newest first."""
    end = time.time() + timeout
    while time.time() < end:
        done = [r for r in cal.runs(eid) if r["status"] not in ("queued", "running")]
        if len(done) >= n:
            return cal.runs(eid)
        time.sleep(0.02)
    raise AssertionError(f"task {eid} did not finish: {cal.runs(eid)}")


def runner(cal, doer, **kw):
    return Runner(cal, doer, tick=0.05, **kw)


def test_a_due_task_runs_once_and_is_done(cal):
    doer, done, changes = Doer(), [], []
    r = runner(cal, doer, on_done=lambda e, run: done.append((e["name"], run["status"])), on_change=lambda: changes.append(1))
    e = cal.add("Mail", "Summarize", "today", "8am", now=at(2026, 10, 19, 7, 0))
    assert r.once(at(2026, 10, 19, 7, 59)) == []                       # not yet
    assert len(r.once(at(2026, 10, 19, 8, 0) + 5)) == 1
    run = settle(cal, e["id"])[0]
    assert (run["status"], run["answer"], run["session"], run["trigger"]) == ("ok", "did Mail", "20261216-080000-abcd", "schedule")
    assert doer.did == ["Mail"] and done == [("Mail", "ok")] and changes
    assert r.once(at(2026, 10, 19, 9, 0)) == [] and doer.did == ["Mail"]   # (a one-off runs once)
    assert cal.event(e["id"])["status"] == "done"


def test_a_repeating_task_moves_to_its_next_day(cal):
    doer = Doer()
    r = runner(cal, doer)
    e = cal.add("Mail", "Summarize", repeat="daily at 8am", now=at(2026, 10, 19, 7, 0))
    r.once(at(2026, 10, 19, 8, 1))
    settle(cal, e["id"])
    assert stamp(cal.event(e["id"])["due"]) == "2026-10-20 08:00"
    assert cal.event(e["id"])["date"] == "2026-10-20" and cal.event(e["id"])["time"] == "08:00"
    assert cal.event(e["id"])["status"] == "scheduled"
    r.once(at(2026, 10, 20, 8, 1))
    settle(cal, e["id"], 2)
    assert doer.did == ["Mail", "Mail"] and stamp(cal.event(e["id"])["due"]) == "2026-10-21 08:00"


def test_a_run_that_fails_or_raises_is_failed_not_a_dead_timer(cal):
    r = runner(cal, Doer(boom=RuntimeError("model gone")))
    e = cal.add("Mail", "p", "today", "8am", now=at(2026, 10, 19, 7, 0))
    r.once(at(2026, 10, 19, 8, 1))
    run = settle(cal, e["id"])[0]
    assert run["status"] == "error" and "RuntimeError: model gone" in run["error"]
    assert cal.event(e["id"])["status"] == "failed"


def test_a_task_whose_time_passed_unseen_is_missed_not_made_up(cal):
    doer = Doer()
    r = runner(cal, doer)
    e = cal.add("Mail", "p", "today", "8am", now=at(2026, 10, 19, 7, 0))
    assert r.once(at(2026, 10, 19, 12, 0)) == []     # the dashboard was off until noon
    run = cal.runs(e["id"])[0]
    assert run["status"] == "missed" and "due 4h ago" in run["error"] and doer.did == []
    assert cal.event(e["id"])["status"] == "missed"
    assert cal.unseen() == 0                                                # (nothing to read)


def test_an_all_day_task_has_until_the_end_of_its_day(cal):
    doer = Doer()
    r = runner(cal, doer)
    e = cal.add("Mail", "p", "2026-10-19", "", now=at(2026, 10, 19, 7, 0))
    assert len(r.once(at(2026, 10, 19, 22, 0))) == 1   # (late, but its day is still on: it runs)
    settle(cal, e["id"])
    assert doer.did == ["Mail"] and cal.event(e["id"])["status"] == "done"
    # ...but not past the day
    f = cal.add("Late", "p", "2026-10-19", "", now=at(2026, 10, 19, 7, 0))
    r.once(at(2026, 10, 20, 9, 0))
    assert cal.runs(f["id"])[0]["status"] == "missed" and "ended before" in cal.runs(f["id"])[0]["error"]
    assert cal.event(f["id"])["status"] == "missed"


def test_a_task_waits_while_you_are_mid_turn_then_runs_or_is_missed(cal):
    mid_turn = [True]
    doer = Doer()
    r = runner(cal, doer, ready=lambda: not mid_turn[0])
    e = cal.add("Mail", "p", "today", "8am", now=at(2026, 10, 19, 7, 0))
    assert r.once(at(2026, 10, 19, 8, 1)) == [] and cal.runs(e["id"]) == []      # waits; its time is kept
    assert stamp(cal.event(e["id"])["due"]) == "2026-10-19 08:00"
    mid_turn[0] = False
    assert len(r.once(at(2026, 10, 19, 8, 4))) == 1
    settle(cal, e["id"])
    # ...but not for ever
    mid_turn[0] = True
    k = cal.add("Late", "p", "today", "9am", now=at(2026, 10, 19, 8, 30))
    r.once(at(2026, 10, 19, 9, 30))
    assert cal.runs(k["id"])[0]["status"] == "missed" and doer.did == ["Mail"]


def test_a_task_still_running_is_not_started_twice(cal):
    gate = threading.Event()
    doer = Doer(wait=gate)
    r = runner(cal, doer)
    e = cal.add("Slow", "p", repeat="*/5 * * * *", now=at(2026, 10, 19, 8, 0))
    cal._run("UPDATE events SET due=? WHERE id=?", (at(2026, 10, 19, 8, 5) + 1, e["id"]))
    r.once(at(2026, 10, 19, 8, 5) + 1)
    assert doer.started.wait(2)
    cal._run("UPDATE events SET due=? WHERE id=?", (at(2026, 10, 19, 8, 10) + 1, e["id"]))   # its next time came; the run before is going on
    r.once(at(2026, 10, 19, 8, 10) + 1)
    assert [x["status"] for x in cal.runs(e["id"])][:2] == ["skipped", "running"]
    assert cal.events()[0]["running"] is True
    gate.set()
    settle(cal, e["id"])
    assert doer.did == ["Slow"]


def test_tasks_run_one_at_a_time_in_the_order_they_came(cal):
    order, gate = [], threading.Event()

    def doer(ev, cancel, on_session):
        order.append(ev["name"])
        gate.wait(2) if ev["name"] == "first" else None
        return {"status": "ok", "answer": "", "error": "", "session": ""}
    r = Runner(cal, doer, tick=0.05)
    a = cal.add("first", "p", "today", "8am", now=at(2026, 10, 19, 7, 0))
    b = cal.add("second", "p", "today", "8:01am", now=at(2026, 10, 19, 7, 0))
    r.once(at(2026, 10, 19, 8, 2))
    time.sleep(0.3)
    assert order == ["first"]                  # the second waits for the first
    assert cal.runs(b["id"])[0]["status"] == "queued"
    gate.set()
    settle(cal, b["id"])
    assert order == ["first", "second"]


def test_run_now_refuses_a_second_run_and_takes_a_one_off_off_its_day(cal):
    gate = threading.Event()
    doer = Doer(wait=gate)
    r = runner(cal, doer)
    e = cal.add("Mail", "p", "today", "8am", now=at(2026, 10, 19, 7, 0))
    r.run_now(e["id"])
    assert doer.started.wait(2)
    with pytest.raises(CalendarError, match="already running"):
        r.run_now(e["id"])
    gate.set()
    run = settle(cal, e["id"])[0]
    assert run["trigger"] == "manual" and cal.event(e["id"])["status"] == "done"   # (a one-off done by hand is off the schedule)
    with pytest.raises(CalendarError, match="no task 9"):
        r.run_now(9)


def test_a_repeating_task_keeps_its_repeats_when_run_by_hand(cal):
    doer = Doer()
    r = runner(cal, doer)
    e = cal.add("Mail", "p", repeat="daily at 8am", now=at(2026, 10, 19, 7, 0))
    nxt = cal.event(e["id"])["due"]
    r.run_now(e["id"])
    settle(cal, e["id"])
    assert cal.event(e["id"])["due"] == nxt and cal.event(e["id"])["status"] == "scheduled"
    assert doer.did == ["Mail"]


def test_stop_ends_a_running_task_and_deleting_it_ends_its_runs(cal):
    doer = Doer(wait=threading.Event())
    r = runner(cal, doer)
    e = cal.add("Mail", "p", "today", "8am", now=at(2026, 10, 19, 7, 0))
    r.run_now(e["id"])
    assert doer.started.wait(2)
    assert r.stop_run(e["id"]) and not r.stop_run(99)
    assert settle(cal, e["id"])[0]["status"] == "cancelled"
    assert cal.event(e["id"])["status"] == "scheduled"     # (stopped by hand: the task stays as it was)
    assert not r.stop_run(e["id"])                         # (nothing left to stop)


def test_a_task_deleted_while_it_waits_does_not_run(cal):
    gate = threading.Event()
    doer = Doer(wait=gate)
    r = runner(cal, doer)
    a, b = cal.add("a", "p", "today", "8am"), cal.add("b", "p", "today", "9am")
    r.run_now(a["id"])
    assert doer.started.wait(2)
    r.run_now(b["id"])
    rid = cal.runs(b["id"])[0]["id"]
    cal.delete(b["id"])
    gate.set()
    settle(cal, a["id"])
    time.sleep(0.2)
    assert doer.did == ["a"] and cal.run(rid) is None   # (its runs went with it)


def test_a_lost_run_is_ended_by_the_next_check(cal):
    r = runner(cal, Doer())
    e = cal.add("Mail", "p", "today", "8am", now=at(2026, 10, 19, 7, 0))
    rid = cal.add_run(e["id"], "running", now=1000.0)
    r.once(1000.0 + calendar.STALE_SECONDS + 1)
    assert cal.run(rid)["status"] == "interrupted" and not cal.active(e["id"])


# ---------------------------------------------------------------- a task done by a real harness

def harness_for(cfg, replies):
    return lambda on_event: Harness(cfg, jev=Jev(cfg, FakeSystemOne(lambda k, q, s: noul_ans(0.9) if k in ("needs_high_end_dev", "in_scope", "necessary") else None)),
                                    llm_factory=lambda p: ScriptedLLM(list(replies)), on_event=on_event)


EVENT = {"id": 1, "name": "Tidy", "prompt": "write the weekly note", "persona": None}


def test_a_task_is_a_turn_in_a_session_of_its_own(cfg):
    sessions = []
    out = calendar.run_event(EVENT, harness_for(cfg, [py("p = save_artifact('note.txt', 'all quiet')\nfinal('Wrote the note.', [p])")]),
                             threading.Event(), 60, sessions.append)
    assert out["status"] == "ok" and "Wrote the note" in out["answer"] and out["error"] == ""
    assert sessions == [out["session"]] and (cfg.workspace / "sessions" / out["session"] / "artifacts" / "note.txt").is_file()


def test_nobody_is_there_to_answer_a_question(cfg):
    out = calendar.run_event(EVENT, harness_for(cfg, [py("a = ask_user('Which folder?', ['a', 'b'])\nfinal('The user said: ' + a)")]),
                             threading.Event(), 60)
    assert out["status"] == "ok" and "nobody is here to answer" in out["answer"]


def test_a_task_that_cannot_be_done_is_an_error(cfg):
    out = calendar.run_event(EVENT, harness_for(cfg, [py("cant_do_it(")] * 3), threading.Event(), 60)
    assert out["status"] in ("error", "ok")   # (a worker that gives up says so in its answer; a crash is an error)
    broken = calendar.run_event(EVENT, lambda on_event: (_ for _ in ()).throw(RuntimeError("no model")), threading.Event(), 60)
    assert broken["status"] == "error" and "RuntimeError: no model" in broken["error"]


def test_a_task_runs_out_of_time_or_is_stopped(cfg):
    class Slow(ScriptedLLM):
        def chat(self, messages):
            time.sleep(0.4)
            return super().chat(messages)
    make = lambda on_event: Harness(cfg, jev=Jev(cfg, FakeSystemOne()), llm_factory=lambda p: Slow([py("import time\ntime.sleep(30)")] * 4), on_event=on_event)
    out = calendar.run_event(EVENT, make, threading.Event(), timeout=0.6)
    assert out["status"] == "error" and "stopped after" in out["error"]
    stop = threading.Event()
    threading.Timer(0.6, stop.set).start()
    assert calendar.run_event(EVENT, make, stop, 60)["status"] == "cancelled"


# ---------------------------------------------------------------- the dashboard

@pytest.fixture
def api(cfg):
    client, app = make_client(cfg, [py("final('Checked the mail.')")] * 6)
    hub = app.state.hub
    post = lambda path, body=None: client.post(f"/api/calendar/{path}", json=body or {}, headers=auth())
    return client, hub, post


def test_the_calendar_api_adds_changes_runs_and_removes_a_task(api):
    client, hub, post = api
    board = client.get("/api/calendar", headers=auth()).json()
    assert board["events"] == [] and board["running"] is True

    c = post("check", {"on": "tomorrow", "at": "8:30"}).json()
    assert c["human"].endswith("at 8:30 AM") and c["due"] > time.time()
    bad = post("check", {"on": "someday"})
    assert bad.status_code == 400 and "could not read" in bad.json()["detail"]
    rep = post("check", {"repeat": "weekdays at 8:30"}).json()
    assert rep["repeat"] == "30 8 * * 1-5" and "repeats weekdays" in rep["human"]

    e = post("add", {"name": "Mail", "prompt": "Check the mail", "on": "tomorrow", "at": "9am"}).json()["event"]
    assert e["human"].endswith("at 9:00 AM") and e["status"] == "scheduled"
    assert post("add", {"name": "Fast", "prompt": "x", "repeat": "* * * * *"}).status_code == 400
    assert post("add", {"name": "Who", "prompt": "x", "on": "tomorrow", "persona": "nobody"}).status_code == 400
    pinned = post("add", {"name": "Pinned", "prompt": "x", "on": "tomorrow", "persona": "daily_assistant"})
    assert pinned.status_code == 200 and pinned.json()["event"]["persona"] == "daily_assistant"

    rev = client.get("/api/calendar", headers=auth()).json()["rev"]
    assert client.get("/api/calendar", params={"rev": rev}, headers=auth()).json()["unchanged"] is True
    u = post("update", {"id": e["id"], "name": "Mail check", "status": "done", "persona": None}).json()["event"]
    assert u["name"] == "Mail check" and u["status"] == "done"
    assert post("update", {"id": 99, "name": "x"}).status_code == 400
    post("update", {"id": e["id"], "status": "scheduled"})

    post("run", {"id": e["id"]})
    end = time.time() + 20
    while time.time() < end and not [r for r in hub.calendar.runs(e["id"]) if r["status"] == "ok"]:
        time.sleep(0.1)
    runs = client.get("/api/calendar/runs", params={"id": e["id"]}, headers=auth()).json()["runs"]
    assert runs[0]["status"] == "ok" and "Checked the mail" in runs[0]["answer"] and runs[0]["session"]
    assert (hub.cfg.workspace / "sessions" / runs[0]["session"]).is_dir() and runs[0]["session"] != hub.harness.session
    board = client.get("/api/calendar", headers=auth()).json()
    assert board["unseen"] == 1 and [x for x in board["events"] if x["id"] == e["id"]][0]["last"]["status"] == "ok"
    post("seen", {})
    assert client.get("/api/calendar", headers=auth()).json()["unseen"] == 0

    assert post("delete", {"id": e["id"]}).json() == {"ok": True} and post("delete", {"id": e["id"]}).status_code == 404
    assert client.get("/api/calendar/runs", params={"id": e["id"]}, headers=auth()).status_code == 400


def test_the_calendar_api_needs_the_token(api):
    client, _, _ = api
    assert client.get("/api/calendar").status_code == 403
    assert client.post("/api/calendar/add", json={}).status_code == 403
    assert client.post("/api/calendar/run", json={"id": 1}, headers={**auth(), "Origin": "http://evil.example"}).status_code == 403


def test_a_run_does_not_touch_the_chat(api):
    client, hub, post = api
    e = post("add", {"name": "Mail", "prompt": "Check the mail", "on": "tomorrow"}).json()["event"]
    session, turns = hub.harness.session, len(hub.turns)
    post("run", {"id": e["id"]})
    end = time.time() + 20
    while time.time() < end and not ([r for r in hub.calendar.runs(e["id"]) if r["status"] == "ok"]
                                     and "calendar_done" in {ev["kind"] for ev in hub.events}):
        time.sleep(0.1)
    assert hub.harness.session == session and len(hub.turns) == turns
    kinds = {ev["kind"] for ev in hub.events}
    assert "calendar_done" in kinds and "turn_start" not in kinds


def test_the_dashboard_starts_the_timer_and_a_task_runs_when_due(cfg):
    cfg.raw = {**cfg.raw, "calendar": {"tick": 0.1}}
    client, app = make_client(cfg, [py("final('Checked the mail.')")] * 4)
    hub = app.state.hub
    e = hub.calendar.add("Mail", "Check", "today", "")
    hub.calendar._run("UPDATE events SET due=? WHERE id=?", (time.time() - 5, e["id"]))   # its time came
    with client:                                                       # (the app's lifespan starts the runner)
        end = time.time() + 20
        while time.time() < end and not [r for r in hub.calendar.runs(e["id"]) if r["status"] == "ok"]:
            time.sleep(0.1)
    assert hub.calendar.runs(e["id"])[0]["status"] == "ok" and hub.calendar.runs(e["id"])[0]["trigger"] == "schedule"
    assert hub.calendar.event(e["id"])["status"] == "done"


def test_the_command_line_adds_lists_and_removes(cfg, monkeypatch, capsys):
    import jevh.config as config
    monkeypatch.setattr(config, "load_config", lambda *a, **k: cfg)
    assert calendar.main(["add", "Mail", "Check the mail", "--on", "tomorrow", "--at", "8:30"]) == 0
    assert "task 1: Mail -" in capsys.readouterr().out
    assert calendar.main(["add", "Bad", "x", "--repeat", "*/1 * * * *"]) == 2
    assert "more often" in capsys.readouterr().err
    calendar.main([])
    assert "at 8:30 AM" in capsys.readouterr().out
    assert calendar.main(["pause", "1"]) == 0 and "off" in capsys.readouterr().out
    assert calendar.main(["done", "1"]) == 0 and "done" in capsys.readouterr().out
    assert calendar.main(["rm", "1"]) == 0 and "removed" in capsys.readouterr().out
