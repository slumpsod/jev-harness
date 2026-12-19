"""The thinking level (config `thinking.level`, the chat bar's picker): what it puts in a model's request, that a model's own
setting wins, that the quick side questions still turn thinking off, and the Settings tab saving it. Live:
evals/bench/thinking_level.py."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jevh import settings as st
from jevh.config import SETTINGS_FILE
from jevh.jev import Jev
from jevh.llm import OpenAICompat, nearest_effort, thinking_level, with_thinking
from jevh.orchestrator import Harness

from conftest import FakeSystemOne, ScriptedLLM
from test_settings import conf, fakes  # noqa: F401

PROVIDERS = {"strata": {"type": "openai", "base_url": "http://127.0.0.1:8083/v1"},
             "hosted": {"type": "openai", "base_url": "https://api.example.com/v1"},
             "claude": {"type": "anthropic"}}


@pytest.mark.parametrize("level,extra", [
    ("auto", None),
    ("none", {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}),
    ("low", {"reasoning_effort": "low"}),
    ("medium", {"reasoning_effort": "medium"}),
    ("high", {"reasoning_effort": "high"}),
    ("xhigh", {"reasoning_effort": "xhigh"})])
def test_a_level_becomes_the_requests_reasoning_effort(level, extra):
    out = with_thinking({"provider": "strata", "model": "q"}, level, PROVIDERS)
    assert out.get("extra") == extra


def test_a_providers_effort_map_renames_the_level():
    prov = {"q4": {"type": "openai", "base_url": "http://127.0.0.1:8083/v1",
                   "reasoning_effort_map": {"medium": "high", "high": "xhigh"}}}
    block = {"provider": "q4", "model": "q"}
    assert with_thinking(block, "medium", prov)["extra"] == {"reasoning_effort": "high"}
    assert with_thinking(block, "high", prov)["extra"] == {"reasoning_effort": "xhigh"}
    assert with_thinking(block, "low", prov)["extra"] == {"reasoning_effort": "low"}
    assert with_thinking(block, "none", prov)["extra"] == {"reasoning_effort": "none",
                                                           "chat_template_kwargs": {"enable_thinking": False}}


def test_a_hosted_server_gets_no_local_only_field_and_a_claude_model_gets_its_effort():
    assert with_thinking({"provider": "hosted", "model": "o"}, "none", PROVIDERS)["extra"] == {"reasoning_effort": "none"}
    assert with_thinking({"provider": "claude", "model": "c"}, "low", PROVIDERS)["effort"] == "low"
    assert with_thinking({"provider": "claude", "model": "c"}, "none", PROVIDERS)["thinking"] is False
    assert with_thinking({"provider": "claude", "model": "c"}, "xhigh", PROVIDERS)["effort"] == "max"


def test_a_models_own_setting_wins():
    own = {"provider": "strata", "model": "q", "extra": {"reasoning_effort": "low"}}
    assert with_thinking(own, "high", PROVIDERS) == own
    off = {"provider": "strata", "model": "q", "extra": {"chat_template_kwargs": {"enable_thinking": False}}}
    assert with_thinking(off, "high", PROVIDERS) == off
    assert with_thinking({"provider": "claude", "model": "c", "effort": "max"}, "low", PROVIDERS)["effort"] == "max"


def test_an_unknown_level_is_auto():
    assert thinking_level({"thinking": {"level": "MEDIUM"}}) == "medium"
    assert thinking_level({}) == "auto" and thinking_level({"thinking": "bogus"}) == "auto"


class Server:
    """An OpenAI-style server on localhost that records each request body and answers "ok". `levels`: the
    reasoning_effort values it takes, refusing others the way llama.cpp does (Qwen4's template)."""

    def __init__(self, levels=None):
        self.bodies = []
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                me.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                effort = me.bodies[-1].get("reasoning_effort")
                if levels and effort and effort not in levels:
                    msg = json.dumps({"error": {"code": 400, "type": "invalid_request_error", "message":
                        f'reasoning_effort "{effort}" is not supported by the chat template, supported levels: {", ".join(levels)}'}}).encode()
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(msg)))
                    self.end_headers()
                    self.wfile.write(msg)
                    return
                chunk = {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
                data = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"


def test_a_turn_sends_the_level_and_a_quick_side_question_still_turns_thinking_off(cfg):
    srv = Server()
    try:
        cfg.providers = {**cfg.providers, "local": {"type": "openai", "base_url": srv.url}}
        cfg.models = {"strong": {"provider": "local", "model": "q"}}
        cfg.raw = {**cfg.raw, "thinking": {"level": "medium"}}
        h = Harness(cfg, jev=Jev(cfg, FakeSystemOne()))
        h.learning = False
        assert h.turn("hi", force="daily_assistant").answer == "ok"
        assert srv.bodies[-1]["reasoning_effort"] == "medium"
        # a quick side question (light Jev's checks, the Newsroom's summaries) lays thinking-off over it
        h._check_llm().chat([{"role": "user", "content": "yes or no?"}],
                            body_extra={"max_tokens": 100, "chat_template_kwargs": {"enable_thinking": False}})
        assert srv.bodies[-1]["chat_template_kwargs"] == {"enable_thinking": False}
        # changed in Settings: the next client is built with the new level
        cfg.raw = {**cfg.raw, "thinking": {"level": "auto"}}
        h.reload_settings()
        h.turn("hi again", force="daily_assistant")
        assert "reasoning_effort" not in srv.bodies[-1]
    finally:
        srv.srv.shutdown()


def test_nearest_effort_steps_to_a_level_the_model_has():
    assert nearest_effort("medium", ["low", "high", "xhigh"]) == "high"      # a tie goes up
    assert nearest_effort("xhigh", ["none", "low", "medium", "high"]) == "high"
    assert nearest_effort("none", ["low", "high", "xhigh", "off"]) == "off"
    assert nearest_effort("medium", ["fast"]) is None and nearest_effort("bogus", ["low"]) is None


def test_a_level_the_server_refuses_is_swapped_for_its_nearest_and_kept():
    srv = Server(levels=["low", "high", "xhigh"])
    try:
        llm = OpenAICompat(srv.url, "q", extra={"reasoning_effort": "medium"})
        assert llm.chat([{"role": "user", "content": "hi"}]).text == "ok"
        assert [b["reasoning_effort"] for b in srv.bodies] == ["medium", "high"]
        llm.chat([{"role": "user", "content": "again"}])                     # no second refusal: high is kept
        assert srv.bodies[-1]["reasoning_effort"] == "high" and len(srv.bodies) == 3
        llm = OpenAICompat(srv.url, "q", extra={"reasoning_effort": "xhigh"})
        llm.chat([{"role": "user", "content": "hi"}])
        assert srv.bodies[-1]["reasoning_effort"] == "xhigh" and len(srv.bodies) == 4
    finally:
        srv.srv.shutdown()


def test_the_settings_tab_saves_the_level_and_reset_puts_auto_back(conf):
    assert st.view(conf)["thinking"] == "auto"
    v = st.save(conf, {"thinking": "low"})
    assert v["thinking"] == "low" and thinking_level(conf.raw) == "low"
    assert "level: low" in (conf.workspace / SETTINGS_FILE).read_text(encoding="utf-8")
    with pytest.raises(st.SettingsError):
        st.save(conf, {"thinking": "extreme"})
    assert st.view(conf)["thinking"] == "low"
    assert st.reset(conf)["thinking"] == "auto"


# ---------------------------------------------------------------- the chat bar's picker: /api/config/thinking
def test_the_picker_saves_even_while_a_turn_runs_and_tells_every_page(conf):
    from test_web import BASE, auth, make_client
    client, app = make_client(conf)
    hub = app.state.hub
    assert client.get("/api/state", headers=auth()).json()["thinking"] == "auto"
    built = hub.harness._llm(hub.harness.personas[conf.default_persona])
    hub.busy.acquire()   # (a turn is running)
    try:
        r = client.post("/api/config/thinking", json={"level": "Medium"}, headers=auth(Origin=BASE))
    finally:
        hub.busy.release()
    assert r.status_code == 200 and r.json() == {"level": "medium"}
    assert client.get("/api/state", headers=auth()).json()["thinking"] == "medium"
    assert client.get("/api/config", headers=auth()).json()["thinking"] == "medium"
    assert any(e["kind"] == "thinking" and e["data"] == {"level": "medium"} for e in hub.since(0))
    # the next client is built with the new level; one already handed to a running task is left alone
    assert hub.harness._llm(hub.harness.personas[conf.default_persona]) is not built
    r = client.post("/api/config/thinking", json={"level": "extreme"}, headers=auth(Origin=BASE))
    assert r.status_code == 400 and "choose one of" in r.json()["detail"]
    assert client.post("/api/config/thinking", json={"level": "low"},
                       headers=auth(Origin="https://evil.example")).status_code == 403
    assert thinking_level(conf.raw) == "medium"


def test_save_thinking_keeps_the_other_saved_choices(conf):
    st.save(conf, {"model": None})
    before = (conf.workspace / SETTINGS_FILE).read_text(encoding="utf-8")
    assert st.save_thinking(conf, "none") == "none"
    after = (conf.workspace / SETTINGS_FILE).read_text(encoding="utf-8")
    assert "level: none" in after and "models:" in before and "models:" in after
    with pytest.raises(st.SettingsError):
        st.save_thinking(conf, "max")


# ---------------------------------------------------------------- the picker, in a real browser
pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")
from test_dashboard_ui import REPLIES, browse, serve  # noqa: E402,F401


@pytest.fixture
def dashboard(conf):
    yield from serve(conf, REPLIES)


def test_the_chat_bar_has_a_thinking_picker_that_saves_at_once(dashboard, conf, browse):
    def flow(page):
        page.goto(dashboard)
        page.wait_for_selector(".hello")
        assert page.input_value("#thinking") == "auto"
        assert page.eval_on_selector_all("#thinking option", "els => els.map(e => e.value)") ==             ["auto", "none", "low", "medium", "high", "xhigh"]
        sent = []
        page.on("request", lambda r: sent.append(r.post_data) if r.method == "POST" and r.url.endswith("/api/config/thinking") else None)
        page.select_option("#thinking", "medium")                                  # no Save button: it is saved now
        page.wait_for_function("document.getElementById('thinking').dataset.saved === 'medium'")
        assert json.loads(sent[-1]) == {"level": "medium"}
        assert "level: medium" in (conf.workspace / SETTINGS_FILE).read_text(encoding="utf-8")
        page.reload()
        page.wait_for_selector(".hello")
        assert page.input_value("#thinking") == "medium"
        # chosen on another device: this page's picker follows (the `thinking` event)
        page.evaluate("fetch('/api/config/thinking', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Jevh-Token': TOKEN}, body: JSON.stringify({level: 'low'})})")
        page.wait_for_function("document.getElementById('thinking').value === 'low'")
        # and it is no longer on the Settings page
        page.click('.rail [data-page="settings"]')
        page.wait_for_selector("#p-settings select[data-set=model]")
        assert page.query_selector("#p-settings select[data-set=thinking]") is None
    browse(flow)
