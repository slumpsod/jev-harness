"""The worker's calendar tool: adding a task on a day ("tomorrow at 8:30", a repeat), what is upcoming, marking
done and putting back, removing, reading runs, an assistant that is not there refused, and the harness pointing
worker REPLs at its own workspace's calendar (not whichever one a fresh config load would find). All offline."""
import time

import pytest

from jevh import calendar as core
from jevh.calendar import CalendarError
from jevh.tools import calendar as tool


@pytest.fixture
def cal(tmp_path, monkeypatch):
    """The worker's tool pointed at a calendar of its own."""
    monkeypatch.setenv("JEVH_CALENDAR_DB", str(tmp_path / "calendar.db"))
    tool._reset()
    yield tool
    tool._reset()


def test_add_puts_a_task_on_its_day_in_the_store_it_was_pointed_at(cal, tmp_path):
    e = cal.add("Morning mail", "Summarize my unread mail", on="tomorrow", at="8:30")
    assert e["id"] and e["time"] == "08:30" and e["status"] == "scheduled"
    assert e["due"] > time.time()
    store = core.Calendar(tmp_path / "calendar.db")      # (the very file JEVH_CALENDAR_DB named)
    assert [x["name"] for x in store.events()] == ["Morning mail"]
    store.close()


def test_a_repeat_and_an_all_day_task(cal):
    r = cal.add("Nightly check", "Check the server is up", repeat="daily at 2am")
    assert r["recur"] == "0 2 * * *" and "every day" in r["repeat_human"]
    d = cal.add("Renew domain", "Renew the domain; log the receipt", on="in 3 days")
    assert d["time"] == "" and "all day" in d["human"]
    assert {x["name"] for x in cal.upcoming(7)} == {"Nightly check", "Renew domain"}
    assert [x["name"] for x in cal.upcoming(1)] == ["Nightly check"]


def test_done_undone_remove_and_runs(cal):
    e = cal.add("Book flight", "Book the flight", on="tomorrow")
    assert cal.done(e["id"])["status"] == "done"
    assert cal.undone(e["id"])["status"] == "scheduled"
    assert cal.runs(e["id"]) == []
    assert cal.remove(e["id"]) is True
    with pytest.raises(CalendarError):
        cal.runs(e["id"])


def test_an_assistant_that_is_not_there_is_refused_with_the_cast(cal):
    with pytest.raises(CalendarError, match="daily_assistant"):
        cal.add("X", "do it", on="tomorrow", persona="nobody_here")
    assert cal.add("X", "do it", on="tomorrow", persona="daily_assistant")["persona"] == "daily_assistant"


def test_a_day_that_is_not_one_says_so(cal):
    with pytest.raises(CalendarError, match="could not read"):
        cal.add("X", "do it", on="the twelfth of never")


def test_a_repeat_overrides_the_asked_time_and_read_back_flags_it(cal):
    r = cal.add("Nightly check", "Check the server", repeat="daily", at="5:00")
    assert r["time"] == "09:00"                                  # the repeat's time won, not the asked 5:00
    rb = r["read_back"]
    assert "9:00" in rb and "5:00" in rb                         # the saved time is stated AND the asked time is named
    assert any(w in rb.lower() for w in ("not used", "instead", "ignored", "overrid", "was not"))
    assert cal.add("Fine", "x", repeat="daily at 5am", at="5:00")["read_back"].count("Note:") == 0   # matching times: no note
    assert cal.add("No repeat", "x", on="tomorrow", at="5:00")["read_back"].count("Note:") == 0      # no repeat: untouched


def test_the_harness_gives_worker_repls_its_own_calendar(cfg):
    from jevh.orchestrator import Harness
    h = Harness(cfg)
    assert h.tool_env["JEVH_CALENDAR_DB"] == str(cfg.workspace / "calendar.db")


def test_add_reads_the_chosen_day_back_in_words_and_the_guide_says_to_pass_it_on(cal):
    r = cal.add("Renew domain", "Renew it", on="in 3 days")
    assert r["human"] in r["read_back"] and "all day" in r["read_back"] and "on='in 3 days'" in r["read_back"]
    assert "at=" not in r["read_back"]                      # no time was given, and none is invented
    t = cal.add("Mail", "Summarize", on="tomorrow", at="8:30")
    assert "8:30 AM" in t["read_back"] and "at='8:30'" in t["read_back"]
    guide = cal.__doc__
    assert "READ IT BACK" in guide and "never 9:00" in guide and "Friday" in guide
