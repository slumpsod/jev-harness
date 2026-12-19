"""Location requests (ask_location): the worker asks, the user taps Share on their phone or browser, and the position goes to
the worker and nowhere else. evals/bench/notebook_fixes.py --stage location is the live bench."""
import json
import threading
from itertools import count
from pathlib import Path

from jevh.bus import Task
from jevh.orchestrator import LOCATION_NO, Harness, parse_location
from jevh.repl import server as repl
from jevh.worker import REPL_CALLS

ROOT = Path(__file__).parent.parent


def test_a_location_reply_reads_as_a_position_a_place_or_a_no():
    got = parse_location('{"lat": 39.75321987, "lon": -105.00012345, "accuracy_m": 12.6}')
    assert got == {"shared": True, "lat": 39.75322, "lon": -105.00012, "accuracy_m": 13}
    assert parse_location("Denver, by Union Station") == {"shared": True, "place": "Denver, by Union Station"}
    assert parse_location(LOCATION_NO)["shared"] is False
    assert parse_location("(no answer from the user within 30 minutes: ...)")["shared"] is False
    denied = parse_location("unavailable: the browser's location permission is off for this site")
    assert denied["shared"] is False and "permission" in denied["why"]
    assert parse_location('{"lat": 900, "lon": 0}')["shared"] is False
    assert parse_location("1234 Main St")["place"] == "1234 Main St"   # (a typed address is not a broken position)


def _harness(events):
    h = Harness.__new__(Harness)
    h._qids, h._questions, h._qlock = count(1), {}, threading.Lock()
    h._cancel = threading.Event()
    h.on_event = lambda k, d: events.append((k, d))
    h.cfg = type("C", (), {"lim": staticmethod(lambda name: 30)})()
    return h


def test_a_request_waits_for_the_tap_and_keeps_the_position_out_of_the_events():
    events = []
    h = _harness(events)
    got = {}
    task, persona = Task(1, None, "user", "p", "t"), type("P", (), {"name": "p"})()
    t = threading.Thread(target=lambda: got.update(h._ask_location(task, persona, "to find the closest print shop")))
    t.start()
    while not h.pending_questions():
        pass
    q = h.pending_questions()[0]
    assert q["kind"] == "location" and "print shop" in q["question"] and q["options"] == [LOCATION_NO] and not got
    h.answer(q["id"], '{"lat": 39.7, "lon": -105.0, "accuracy_m": 20}')
    t.join(5)
    assert got["lat"] == 39.7
    assert "39.7" not in json.dumps([d.get("answer") for k, d in events if k == "answered"])


def test_a_scheduled_task_says_no_to_a_location_request():
    src = (ROOT / "jevh" / "calendar.py").read_text(encoding="utf-8")
    assert 'get("kind") == "location"' in src


def test_the_page_sends_a_position_only_from_the_share_button():
    page = (ROOT / "jevh" / "web" / "static" / "index.html").read_text(encoding="utf-8")
    assert page.count("getCurrentPosition") == 1 and "shareLocation(loc.dataset.loc, loc)" in page
    assert "isSecureContext" in page


def test_the_worker_gets_ask_location_in_its_repl():
    assert repl.G["ask_location"] is repl.ask_location and "ask_location" in REPL_CALLS
