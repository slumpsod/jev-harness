"""The orb's chat (jevh/orb_chat.py, jevh/hotkey.py, the hub's /api/orb), offline.

The bubble used to show the newest turn's answer as the answer to whatever you had just sent. These are the ways that went
wrong, each replayed the way the hub reports it, then end to end against a real hub (fake Jev, scripted worker): the
message sent while another turn runs, a progress question, a new or loaded session, an answered question, an error, a send
that failed. The windows themselves are checked live (docs/devices.md)."""
from __future__ import annotations

import threading
import time

import pytest

from jevh import hotkey
from jevh.orb_chat import ChatState


def turn(i, msg, status="done", answer=None, persona="daily_assistant"):
    return {"id": i, "message": msg, "status": status, "answer": answer if answer is not None else f"answer to {msg}",
            "persona": persona}


def state(*turns, busy=None, session="s1", question=None, said=(), seq=0):
    if busy is None:
        busy = any(t["status"] == "running" for t in turns)
    return {"session": session, "busy": busy, "turns": list(turns), "question": question, "said": list(said), "seq": seq}


def fresh(*turns, **kw):
    c = ChatState()
    assert c.update(state(*turns, **kw)) is False        # what was there before is not news
    return c


# ---------------------------------------------------------------------- the wrong-message cases, one by one
def test_a_message_queued_behind_a_running_turn_gets_its_own_answer_not_the_running_ones():
    a = turn(1, "build the page", "running", "")
    c = fresh(a)
    c.sent("what's on my calendar?")
    c.delivered({"interjected": {"outcome": "queued", "kind": "separate", "text": "what's on my calendar?"}})
    assert c.bubble["kind"] == "waiting" and c.bubble["status"].startswith("Queued")
    # the running turn ends: before, its answer popped out as the calendar's
    assert c.update(state(turn(1, "build the page", answer="built it"), turn(2, "what's on my calendar?", "running", ""),
                          busy=True)) is False
    assert c.bubble["kind"] == "waiting" and c.bubble["you"] == "what's on my calendar?"
    assert c.update(state(turn(1, "build the page", answer="built it"), turn(2, "what's on my calendar?"))) is True
    assert c.bubble["kind"] == "reply" and c.bubble["text"] == "answer to what's on my calendar?"
    assert c.pending is None


def test_the_answer_comes_even_when_the_hub_reports_the_turn_before_the_send_returns():
    c = fresh(turn(3, "hi"))
    c.sent("17 times 23?")
    c.update(state(turn(3, "hi"), turn(4, "17 times 23?", "running", "")))   # (turn_start arrived first)
    assert c.bubble["kind"] == "waiting" and c.bubble["status"] == "Working" and c.bubble["who"] == "daily assistant"
    c.delivered({"turn": {"id": 4}})
    assert c.update(state(turn(3, "hi"), turn(4, "17 times 23?", answer="391"))) is True
    assert c.bubble["text"] == "391" and c.bubble["you"] == "17 times 23?"
    assert c.update(state(turn(3, "hi"), turn(4, "17 times 23?", answer="391"))) is False    # shown once


def test_another_surfaces_turn_ending_does_not_answer_the_message_still_waiting():
    c = fresh(turn(1, "old"))
    c.sent("mine")
    c.delivered({"turn": {"id": 3}})
    # the phone's turn 2 ended while ours (3) runs
    assert c.update(state(turn(1, "old"), turn(2, "from the phone"), turn(3, "mine", "running", ""))) is False
    assert c.bubble["kind"] == "waiting" and c.bubble["you"] == "mine"
    c.update(state(turn(2, "from the phone"), turn(3, "mine")))
    assert c.bubble["text"] == "answer to mine"


def test_a_message_added_to_the_running_task_shows_that_tasks_answer_under_your_words():
    c = fresh(turn(5, "write the report", "running", ""))
    c.sent("use bullet points")
    c.delivered({"interjected": {"outcome": "corrected", "kind": "correction", "text": "use bullet points"}})
    assert c.bubble["status"] == "Added to the running task"
    c.update(state(turn(5, "write the report", "running", ""), busy=True))
    assert c.bubble["status"] == "Added to the running task"
    assert c.update(state(turn(5, "write the report", answer="- one\n- two"))) is True
    assert c.bubble["text"] == "- one\n- two" and c.bubble["you"] == "use bullet points"


def test_a_progress_question_gets_the_quick_line_then_the_side_answer_never_the_tasks_final_one():
    c = fresh(turn(5, "write the report", "running", ""), seq=40)
    c.sent("how's it going?")
    c.delivered({"interjected": {"outcome": "status", "answer": "Step 3: drafting.", "aside": True}})
    assert c.bubble["kind"] == "note" and c.bubble["text"] == "Step 3: drafting."
    assert c.update(state(turn(5, "write the report", "running", ""), seq=44,
                          said=[{"seq": 30, "kind": "aside", "answer": "an older one"},
                                {"seq": 43, "kind": "aside", "answer": "Drafting section 2 of 4."}])) is True
    assert c.bubble["kind"] == "reply" and c.bubble["text"] == "Drafting section 2 of 4." and c.bubble["you"] == "how's it going?"
    assert c.pending is None
    # the task then ends: its answer pops out on its own, for what it was asked
    assert c.update(state(turn(5, "write the report", answer="the report"), seq=50)) is True
    assert c.bubble["you"] == "write the report"


def test_a_new_session_numbers_its_turns_afresh_and_they_still_pop_out():
    c = fresh(turn(12, "late"), session="old")
    c.update(state(session="new"))
    c.sent("first in the new one")
    c.update(state(turn(1, "first in the new one", "running", ""), session="new"))
    assert c.update(state(turn(1, "first in the new one"), session="new")) is True   # before: id 1 < 12, never shown
    assert c.bubble["text"] == "answer to first in the new one"


def test_loading_a_past_session_does_not_pop_its_last_answer_as_new():
    c = fresh(turn(2, "today"), session="today")
    assert c.update(state(*[turn(i, f"old {i}") for i in range(1, 9)], session="last-week")) is False
    assert c.bubble is None                                                            # before: "answer to old 8" popped


def test_an_answered_question_does_not_come_back_while_the_hub_catches_up():
    c = fresh(turn(1, "deploy", "running", ""))
    q = {"id": "q1", "question": "Go ahead?", "options": ["Yes", "No"], "secret": False}
    assert c.update(state(turn(1, "deploy", "running", ""), question=q)) is True
    c.answered("q1")
    c.dismiss()
    assert c.update(state(turn(1, "deploy", "running", ""), question=q)) is False    # still listed for a moment
    assert not c.bubble_open and c.bubble["kind"] == "waiting"
    q2 = {"id": "q2", "question": "And the database?", "options": [], "secret": False}
    assert c.update(state(turn(1, "deploy", "running", ""), question=q2)) is True    # a new one does


def test_errors_and_stops_end_the_wait_instead_of_working_forever():
    c = fresh()
    c.sent("check the calendar")
    c.delivered({"turn": {"id": 1}})
    assert c.update(state(turn(1, "check the calendar", "error", "ConnectionError: Jev is down"))) is True
    assert c.bubble["kind"] == "error" and "Jev is down" in c.bubble["text"] and c.pending is None
    c.sent("again")
    c.delivered({"turn": {"id": 2}})
    assert c.update(state(turn(2, "again", "cancelled", ""))) is True
    assert c.bubble["kind"] == "note" and c.bubble["label"] == "Stopped"
    c.sent("/stop")
    c.delivered({"interjected": {"outcome": "stopped"}})
    assert c.bubble["label"] == "Stopped" and c.pending is None


def test_a_send_that_fails_says_so_and_puts_the_words_back_in_the_bar():
    c = fresh()
    c.sent("hello there")
    assert c.delivered({"error": "Failed to fetch"}) is True
    assert c.bubble["kind"] == "error" and c.bubble["label"] == "Not sent" and c.text == "hello there"
    assert c.pending is None and c.char(13) == ("send", "hello there")


def test_an_older_page_that_only_reports_the_last_turn_still_works():
    c = ChatState()
    c.update({"busy": False, "last": turn(4, "hi")})
    c.sent("17 times 23?")
    c.update({"busy": True, "last": turn(5, "17 times 23?", "running", "")})
    assert c.update({"busy": False, "last": turn(5, "17 times 23?", answer="391")}) is True and c.bubble["text"] == "391"


# ---------------------------------------------------------------------- typing
def test_the_bar_recalls_what_was_sent_and_moves_by_words():
    c = ChatState()
    for w in ("first one", "second one"):
        for ch in w:
            c.char(ord(ch))
        c.sent(c.char(13)[1])
    c.key(0x26)
    assert c.text == "second one"
    c.key(0x26)
    assert c.text == "first one"
    c.key(0x28); c.key(0x28)
    assert c.text == ""
    for ch in "alpha beta gamma":
        c.char(ord(ch))
    c.key(0x25, ctrl=True)
    assert c.caret == len("alpha beta ")
    c.key(0x24); c.key(0x27, ctrl=True)
    assert c.caret == len("alpha")
    c.key(0x26)
    assert c.text == "alpha beta gamma"                       # (up only recalls into an empty bar)


# ---------------------------------------------------------------------- the hotkey
def test_hotkeys_are_tidied_and_the_ones_that_would_break_typing_are_refused():
    assert hotkey.parse("ctrl+alt+space") == ("Ctrl+Alt+Space", hotkey.MOD_CONTROL | hotkey.MOD_ALT, 0x20)
    assert hotkey.parse("Shift + Win + j")[0] == "Shift+Win+J"
    assert hotkey.parse("Alt+F9") == ("Alt+F9", hotkey.MOD_ALT, 0x78)
    assert hotkey.parse("Ctrl+`")[2] == 0xC0
    assert hotkey.normalize("") == "" and hotkey.normalize("off") == "" and hotkey.normalize(None) == ""
    for bad in ("Space", "Shift+A", "Alt+Space", "Ctrl+Space", "Win+L", "Ctrl+Alt+", "Super+K", "Ctrl+Foo"):
        with pytest.raises(hotkey.HotkeyError):
            hotkey.parse(bad)


# ---------------------------------------------------------------------- end to end: a real hub, its own answers
def _hub(cfg, slow_first=1.5):
    from fastapi.testclient import TestClient

    from jevh.jev import Jev
    from jevh.orchestrator import Harness
    from jevh.web.server import create_app

    from conftest import FakeSystemOne, ScriptedLLM, py
    from test_web import BASE, TOKEN, rules

    calls = {"n": 0}
    lock = threading.Lock()
    asked = ("build the page", "then check my calendar", "say hello there")

    class Echo(ScriptedLLM):   # each turn answers for the message it was given; the first one slowly
        def chat(self, messages, **kw):
            with lock:
                calls["n"] += 1
                n = calls["n"]
            if n == 1:
                time.sleep(slow_first)
            text = "\n".join(str(m.get("content", "")) for m in messages)
            said = max(asked, key=lambda a: text.rfind(a))
            self.replies = [py(f"final('reply to {said}')")]
            return super().chat(messages)

    def factory(on_event, session=None):
        return Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), on_event=on_event, llm_factory=lambda p: Echo([]))
    client = TestClient(create_app(cfg, port=8740, harness_factory=factory, token=TOKEN), base_url=BASE)
    return client, {"X-Jevh-Token": TOKEN}


def _follow(client, h, c, until, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        c.update(client.get("/api/orb", headers=h).json())
        if until(c):
            return
        time.sleep(0.05)
    raise AssertionError(f"the bubble never got there: {c.bubble}")


def test_end_to_end_a_message_sent_while_a_turn_runs_is_answered_by_its_own_turn(cfg):
    client, h = _hub(cfg)
    c = ChatState()
    c.update(client.get("/api/orb", headers=h).json())
    c.sent("build the page")
    c.delivered(client.post("/api/chat", json={"message": "build the page"}, headers=h).json())
    _follow(client, h, c, lambda c: c.busy)
    c.sent("then check my calendar")
    res = client.post("/api/chat", json={"message": "then check my calendar", "kind": "separate"}, headers=h).json()
    assert res["interjected"]["outcome"] == "queued"
    c.delivered(res)
    seen = []
    deadline = time.time() + 20
    while c.pending is not None and time.time() < deadline:   # every bubble on the way
        c.update(client.get("/api/orb", headers=h).json())
        seen.append(dict(c.bubble))
        time.sleep(0.03)
    assert c.pending is None
    replies = [b for b in seen if b["kind"] == "reply"]
    assert replies and all(b["you"] == "then check my calendar" for b in replies)   # never the first turn's answer
    assert c.bubble["kind"] == "reply" and c.bubble["you"] == "then check my calendar" and c.bubble["text"] == "reply to then check my calendar"


def test_end_to_end_the_orb_view_is_small_and_names_the_session(cfg):
    client, h = _hub(cfg, slow_first=0)
    client.post("/api/chat", json={"message": "say hello there"}, headers=h)
    deadline = time.time() + 20
    while time.time() < deadline:
        v = client.get("/api/orb", headers=h).json()
        if v["turns"] and v["turns"][-1]["status"] != "running":
            break
        time.sleep(0.05)
    assert set(v) >= {"session", "busy", "seq", "turns", "question", "questions", "said", "appearance"}
    assert set(v["turns"][-1]) == {"id", "message", "status", "answer", "persona", "seconds"}   # no traces, no usage
    assert v["turns"][-1]["answer"] == "reply to say hello there" and v["session"]
    assert v["appearance"]["orb_hotkey"] == "Alt+Win+J"
    assert client.get("/api/orb").status_code in (401, 403)                                   # behind the token


def test_the_orb_page_reports_what_the_send_did_and_reads_the_orb_view():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "jevh" / "web" / "static" / "orb.html").read_text(encoding="utf-8")
    assert 'api("/api/orb")' in page and "app().delivered(res)" in page and "delivered({error:" in page
    assert '"interject"' in page and "hotkey: ap.orb_hotkey" in page and "orb.seen." in page
