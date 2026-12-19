"""The MCP servers a harness started stop when the harness is dropped: Hub.reset and Hub.load close the harness
they replace, a calendar task closes its own, and Harness.close is safe to call twice and never raises. All offline: each
harness's close is recorded (or a fake MCP hub's close is), nothing is started."""
import threading

import pytest

from jevh import calendar
from jevh.jev import Jev
from jevh.orchestrator import Harness
from jevh.web.server import create_app

import jevh.tools.browser as browser_tool

from conftest import FakeSystemOne, ScriptedLLM, noul_ans, py
from test_calendar import EVENT, harness_for
from test_web import TOKEN


def rules(k, q, s):
    if k in ("needs_high_end_dev", "in_scope", "necessary"):
        return noul_ans(0.9)


def fake_mcp(closed, boom=False):
    def close(self):   # (a method, like the real McpHub.close)
        if boom:
            raise RuntimeError("the process was already gone")
        closed.append("mcp")
    return type("FakeMcp", (), {"close": close, "errors": {}})()


def test_close_stops_the_mcp_servers_and_only_those(cfg):
    h = Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: ScriptedLLM([]))
    closed: list[str] = []
    h.mcp = fake_mcp(closed)
    h.close()
    h.close()   # (safe twice: the hub may already be closing it)
    assert closed == ["mcp"] and h.mcp is None


def test_close_never_raises(cfg):
    h = Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: ScriptedLLM([]))
    h.mcp = fake_mcp([], boom=True)
    h.close()   # (a harness being dropped has nothing left to fail at)
    assert h.mcp is None


def hub_factory(cfg, closed):
    def make(on_event, session=None):
        h = Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: ScriptedLLM([]),
                    on_event=on_event, session=session)
        h.close = lambda: closed.append(h.session)   # (what the hub owes the harness it replaces)
        return h
    return make


def test_reset_closes_the_harness_it_replaces(cfg, monkeypatch):
    monkeypatch.setattr(browser_tool, "close_kept", lambda folder: None)   # (no real browser in a test)
    closed: list[str] = []
    app = create_app(cfg, port=8741, harness_factory=hub_factory(cfg, closed), token=TOKEN)
    hub = app.state.hub
    old = hub.harness.session
    hub.reset()
    assert closed == [old] and hub.harness.session != old


def test_loading_a_past_session_closes_the_one_it_replaces(cfg, monkeypatch):
    monkeypatch.setattr(browser_tool, "close_kept", lambda folder: None)   # (no real browser in a test)
    closed: list[str] = []
    app = create_app(cfg, port=8741, harness_factory=hub_factory(cfg, closed), token=TOKEN)
    hub = app.state.hub
    first = hub.harness.session
    hub.reset()
    second = hub.harness.session
    assert closed == [first]
    out = hub.load(first)
    assert out["session"] == first and closed == [first, second]


def test_a_calendar_task_closes_the_harness_of_its_own(cfg):
    closed: list[str] = []
    make = harness_for(cfg, [py("p = save_artifact('note.txt', 'all quiet')\nfinal('Wrote the note.', [p])")])

    def factory(on_event):
        h = make(on_event)
        h.close = lambda: closed.append(h.session)   # (the task's harness goes out of scope with the run)
        return h

    out = calendar.run_event(EVENT, factory, threading.Event(), 60)
    assert out["status"] == "ok" and closed == [out["session"]]


def test_a_job_whose_harness_cannot_be_built_closes_nothing_and_reports_it(cfg):
    out = calendar.run_event(EVENT, lambda on_event: (_ for _ in ()).throw(RuntimeError("no model")), threading.Event(), 60)
    assert out["status"] == "error" and "RuntimeError: no model" in out["error"]   # (the finally breaks no path)
