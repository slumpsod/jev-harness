"""The floating orb (jevh/orb_art.py, jevh/orb.py, the hub's /orb page, jevh/app.py's bubble), offline.

The window itself is Windows-only and drawn by Windows; it was checked live on the screen (2026-10-12): see
docs/devices.md. These test what can be tested without a desktop: the pictures, where it settles, the chat page behind
sign-in, and the app's click logic. The bubble driven in Chromium (moods through a question) is in test_dashboard_ui.py.
"""
from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from jevh import orb_art
from jevh.jev import Jev
from jevh.orchestrator import Harness
from jevh.web.server import create_app

from conftest import FakeSystemOne, ScriptedLLM, choice_ans

R = 30


def test_frames_are_premultiplied_water_with_click_through_corners():
    f = orb_art.frame(0.1, R, "idle")
    w, h = orb_art.size_for(R)
    assert f.shape == (h, w, 4) and f.dtype == np.uint8
    a = f[..., 3].astype(int)
    assert a[0, 0] == 0 and a[-1, -1] == 0 and a[0, -1] == 0          # see-through corners: clicks pass to the desktop
    assert a[h // 2, w // 2] > 150                                     # the water catches them
    assert (f[..., :3].astype(int) <= a[..., None] + 1).all()           # premultiplied, as UpdateLayeredWindow wants
    assert len(orb_art.frames(R, "idle")) == int(orb_art.LOOP * orb_art.FPS)


def test_each_mood_glows_its_own_colour():
    w, h = orb_art.size_for(R)
    gx, gy = w // 2, int(h / 2 + 0.08 * R + 1.25 * R)                   # just below the water: glow only
    idle, attention = orb_art.frame(0.0, R, "idle"), orb_art.frame(0.0, R, "attention")
    b, g, r = (int(v) for v in idle[gy, gx, :3])
    assert b > r                                                        # cyan
    b, g, r = (int(v) for v in attention[gy, gx, :3])
    assert r > b                                                        # amber: it needs you
    working = orb_art.frame(0.0, R, "working")
    assert working[gy, gx, 3] > idle[gy, gx, 3]                         # brighter while it works


def test_it_settles_against_the_nearer_side():
    from jevh.orb_art import MARGIN, settle
    area = (0, 0, 1920, 1040)
    x, y = settle(1500, 300, 120, 100, area)
    assert x > 1800 - 120 and y == 300                                  # right half: the right edge
    x, y = settle(200, 2000, 120, 100, area)
    assert x < MARGIN and y == 1040 - 100                               # left half, and back above the taskbar


def test_an_orb_saved_on_a_monitor_that_is_gone_comes_back_onto_one_that_is_there():
    from jevh.orb_art import on_screen
    laptop = [(0, 0, 1920, 1032)]
    assert on_screen(1780, 400, 150, 126, laptop) == (1780, 400)                    # on screen: left where it was
    x, y = on_screen(7516, 432, 150, 126, laptop)                                  # saved beside a big monitor (live, 2026-11-28)
    assert 1920 - 150 <= x + 75 <= 1920 and y == 432                                # the right edge of the laptop's screen
    x, y = on_screen(-3000, 5000, 150, 126, [(0, 0, 1920, 1032), (1920, 0, 4480, 1400)])
    assert x < 200 and y == 1032 - 126                                              # the nearer screen, above the taskbar
    assert on_screen(5, 5, 150, 126, []) == (5, 5)                                  # (no screens known: as it was)


def rules(k, q, s):
    if k == "persona":
        return choice_ans("daily_assistant", 0.9, q["criteria"])


def test_the_bubble_page_is_behind_the_same_sign_in(cfg):
    def factory(on_event, session=None):
        return Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: ScriptedLLM([]), on_event=on_event)
    c = TestClient(create_app(cfg, port=8740, harness_factory=factory, token="tok", allow_hosts=["box.ts.net:10000"],
                              access_key="k3y"), base_url="http://127.0.0.1:8740")
    page = c.get("/orb")
    assert page.status_code == 200 and 'TOKEN = "tok"' in page.text
    assert c.get("/orb", headers={"Host": "box.ts.net:10000"}).status_code == 403
    assert c.get("/orb?key=k3y", headers={"Host": "box.ts.net:10000"}).status_code == 200


class _Fake:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append(name)


def test_a_click_on_the_orb_toggles_the_bubble(monkeypatch):
    from jevh.app import App
    app = App({"role": "device", "hub": "https://hub:10000"})
    app.bubble, app.orb = _Fake(), _Fake()
    monkeypatch.setattr(app, "place_bubble", lambda: None)
    app.orb_clicked()
    assert app.bubble_visible and "show" in app.bubble.calls
    app.orb_clicked()
    assert not app.bubble_visible and "hide" in app.bubble.calls
    app.bubble_visible = True
    app.hide_bubble()                        # it lost the focus to a click on the orb ...
    app.orb_clicked()                        # ... and that click is the one that arrives now: it stays closed
    assert not app.bubble_visible
    app.main_shown()                         # the main window came back: the orb goes, and the bubble with it
    assert "hide" in app.orb.calls


def test_the_app_title_bar_script_is_served_to_every_app_page(cfg):
    """jevh/web/static/app-chrome.js: open (the sign-in page needs it), included by the dashboard, the sign-in page and
    the app's first-run page; it does nothing outside the app (it waits for pywebview's frameless window)."""
    def factory(on_event, session=None):
        return Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: ScriptedLLM([]), on_event=on_event)
    app = create_app(cfg, port=8740, harness_factory=factory, token="tok", allow_hosts=["box.ts.net:10000"])
    app.state.hub.accounts.add_user("jed", "correct horse")
    c = TestClient(app, base_url="http://127.0.0.1:8740")
    js = c.get("/app-chrome.js", headers={"Host": "box.ts.net:10000"})              # before signing in, from elsewhere
    assert js.status_code == 200 and "javascript" in js.headers["content-type"] and "app-region: drag" in js.text
    assert "win_state" in js.text and "frameless" in js.text                          # inert unless the app says so
    assert '<script src="/app-chrome.js">' in c.get("/").text
    assert '<script src="/app-chrome.js">' in c.get("/login", headers={"Host": "box.ts.net:10000"}).text
    from jevh.app import setup_html
    page = setup_html()
    assert "app-region: drag" in page and 'class="app-drag"' in page


def test_the_orb_is_the_apps_icon(tmp_path):
    from PIL import Image
    img = orb_art.icon_image(64)
    assert img.size == (64, 64) and img.mode == "RGBA"
    assert img.getpixel((0, 0))[3] < 40 and img.getpixel((32, 32))[3] > 150    # a drop on nothing
    orb_art.write_icon(tmp_path / "orb.ico")
    assert (16, 16) in Image.open(tmp_path / "orb.ico").info["sizes"]


# ---------------------------------------------------------------------- the orb's own chat (bar + speech bubbles)
def test_the_bar_takes_typing_and_sends_on_enter():
    from jevh.orb_chat import ChatState
    c = ChatState()
    for ch in "hello wrld":
        c.char(ord(ch))
    c.key(0x25); c.key(0x25); c.key(0x25)          # left x3: before "rld"
    c.char(ord("o"))
    assert c.text == "hello world" and c.caret == 8
    c.char(127)                                     # ctrl+backspace: a word
    assert c.text == "hello rld"
    c.char(1); c.char(ord("x"))                     # ctrl+a, then typing replaces it
    assert c.text == "x"
    assert c.char(13) == ("send", "x") and c.text == ""
    assert c.char(13) is None                       # nothing to send
    assert c.char(27) == ("close",)


def test_the_bubble_follows_the_conversation():
    from jevh.orb_chat import ChatState
    c = ChatState()
    old = {"id": 4, "message": "hi", "answer": "hello", "status": "done"}
    assert c.update({"busy": False, "last": old}) is False and c.bubble is None     # what was already answered is not news
    c.sent("17 times 23?")
    assert c.bubble["kind"] == "waiting" and c.bubble_open
    c.update({"busy": True, "last": {"id": 5, "message": "17 times 23?", "status": "running", "persona": "daily_assistant"}})
    assert c.bubble["status"] == "Working" and c.bubble["who"] == "daily assistant"
    q = {"id": "q1", "question": "Go ahead?", "options": ["Yes", "No"], "secret": False}
    assert c.update({"busy": True, "last": {"id": 5, "status": "running"}, "question": q}) is True
    assert c.bubble["kind"] == "question" and c.bubble["options"] == ["Yes", "No"]
    assert c.char(ord("Y")) is None and c.char(13) == ("answer", "q1", "Y")       # typed answers go to the question
    c.answered()
    assert c.update({"busy": False, "last": {"id": 5, "message": "17 times 23?", "answer": "391", "status": "done",
                                             "persona": "daily_assistant"}}) is True
    assert c.bubble["kind"] == "reply" and c.bubble["text"] == "391" and c.awaiting is None
    assert c.update({"busy": False, "last": {"id": 5, "answer": "391", "status": "done"}}) is False   # shown once
    c.update({"busy": True, "question": {"id": "pw", "question": "Password?", "options": [], "secret": True}})
    assert c.secret                                                                 # the bar hides what is typed


def test_the_bar_and_bubble_are_drawn_with_their_clickable_parts():
    from jevh import orb_chat_art as a
    bar, regions = a.draw_bar("hello", 420, 1.5)
    assert bar.mode == "RGBA" and bar.getpixel((0, 0))[3] == 0 and "send" in regions        # see-through around the pill
    narrow, regions = a.draw_bar("hello", 50, 1.5)                                            # still sliding out: no text yet
    assert "send" not in regions
    img, regions, overflow = a.draw_bubble({"kind": "question", "text": "Go ahead?", "options": ["Yes", "No", "Later"]}, 1.0)
    assert {"close", "open", "option:0", "option:2"} <= set(regions) and overflow == 0
    long = "\n\n".join(f"Paragraph {i}: " + "words " * 40 for i in range(12))
    img, regions, overflow = a.draw_bubble({"kind": "reply", "text": long}, 1.0)
    assert overflow > 0 and img.height < 420                                                   # a long reply scrolls
    _, _, after = a.draw_bubble({"kind": "reply", "text": long}, 1.0, scroll=10 ** 6)
    assert after == overflow
    assert len(a.premultiplied(img)) == img.width * img.height * 4


def test_more_glass_shows_more_of_what_is_behind_frosted():
    from PIL import Image
    from jevh import orb_chat_art as a
    assert a.tint_alpha(0) == 250 and a.tint_alpha(a.GLASS) == a.PANEL_A and a.tint_alpha(100) == 110
    assert a.tint_alpha(-5) == 250 and a.tint_alpha(500) == 110
    solid, _ = a.draw_bar("hi", 420, 1.0, glass=0)
    glassy, _ = a.draw_bar("hi", 420, 1.0, glass=100)
    mid = (solid.width // 3, solid.height // 2)
    assert glassy.getpixel(mid)[3] < solid.getpixel(mid)[3]                                   # the tint lets more through
    behind = Image.new("RGB", glassy.size, (255, 0, 0))                                       # a red wall behind it
    frosted = a.frost(glassy, a.frost_backdrop(behind, 100))
    r, g, b, al = frosted.getpixel(mid)
    assert al == 255 and r > g + 40                                                           # opaque glass, tinted by the red
    edge = (glassy.width // 2, glassy.height - 4)                                              # the shadow under the pill
    assert glassy.getpixel(edge)[3] > 0 and frosted.getpixel(edge) == glassy.getpixel(edge)    # is as it was
    assert a.frost(glassy, None) is glassy and a.frost(glassy, behind.resize((5, 5))) is glassy   # nothing (right) behind
    bubble, _, _ = a.draw_bubble({"kind": "reply", "text": "391"}, 1.0, glass=70)
    assert "shape" in bubble.info and bubble.info["shape"].size == bubble.size


def test_the_glass_level_reaches_the_orb_with_the_conversation(cfg):
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "jevh" / "web" / "static" / "orb.html").read_text(encoding="utf-8")
    assert "glass: ap.orb_glass" in page and '"appearance"]' in page         # reported with the state; the event refreshes it
    def factory(on_event, session=None):
        return Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: ScriptedLLM([]), on_event=on_event)
    c = TestClient(create_app(cfg, port=8740, harness_factory=factory, token="tok"), base_url="http://127.0.0.1:8740")
    assert c.get("/api/state", headers={"X-Jevh-Token": "tok"}).json()["appearance"] == {"orb_glass": 10, "orb_hotkey": "Alt+Win+J"}


def test_what_the_assistant_says_mid_task_pops_out_of_the_orb():
    """A worker's say() (an answer to a question sent while it works) shows in the bubble at once and stays there while
    the task runs; the finished answer replaces it."""
    from jevh.orb_chat import ChatState
    c = ChatState()
    running = {"busy": True, "turns": [{"id": 3, "message": "find the primes", "status": "running"}]}
    assert c.update({**running, "told": {"seq": 5, "text": "an old one"}}) is False      # the first look: not news
    c.sent("which computer is this on?")
    c.delivered({"interjected": {"outcome": "corrected"}})                              # it joined the running task
    assert c.update({**running, "told": {"seq": 9, "text": "On DESKTOP-AUIDSM2.", "persona": "high_end_dev"}}) is True
    assert c.bubble["text"] == "On DESKTOP-AUIDSM2." and c.bubble_open
    assert c.update({**running, "told": {"seq": 9, "text": "On DESKTOP-AUIDSM2."}}) is False
    assert c.bubble["text"] == "On DESKTOP-AUIDSM2."                                      # not swapped for "Working"
    done = {"busy": False, "told": {"seq": 9, "text": "On DESKTOP-AUIDSM2."},
            "turns": [{"id": 3, "message": "find the primes", "status": "done", "answer": "25,997 primes."}]}
    assert c.update(done) is True and c.bubble["text"] == "25,997 primes."


def test_the_app_says_when_its_dashboard_cannot_start_and_tries_again(cfg, monkeypatch, tmp_path):
    """Issue #4: with the port still taken after a quit-and-relaunch, the app carried on with no dashboard and every later
    launch was sent to it. Now _serve reports why, retries, and a later attempt starts it once the port is free."""
    import socket
    from jevh import app as appmod
    from jevh.app import App, dashboard_up
    monkeypatch.setattr(appmod, "RETRY_PAUSE", 0)                      # (the retries' pauses)
    monkeypatch.setattr("jevh.config.load_config", lambda *a, **k: cfg)
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    a = App({"role": "hub", "port": port})
    assert a._serve(port, []) is False and "in use" in a.serve_error
    blocker.close()
    assert a._serve(port, []) is True and dashboard_up(port)
    a.server.should_exit = True


def test_the_error_page_names_the_reason_and_offers_to_try_again():
    from jevh.app import App
    a = App({"role": "hub", "port": 8799})

    class Window:
        html = ""

        def load_html(self, text):
            self.html = text
    a.window, a.serve_error = Window(), "port 8799 is in use by another program"
    a._chrome_ready.set()
    a.show_serve_error(8799)
    assert "didn't start" in a.window.html and "port 8799 is in use" in a.window.html
    assert "pywebview.api.retry_serve()" in a.window.html
