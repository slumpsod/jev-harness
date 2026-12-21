"""jevh/engine.py: a provider's engine: block starts its server when a call finds it down, once, and stops it."""
from __future__ import annotations

import json
import socket
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from jevh import engine as eng_mod
from jevh.engine import Engine, EngineError

FAKE = textwrap.dedent('''
    import http.server, sys, time
    port, delay, marker = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
    open(marker, "a").write("start\\n")
    t0 = time.time()
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = time.time() - t0 >= delay
            self.send_response(200 if ok else 503); self.end_headers(); self.wfile.write(b"ok" if ok else b"loading")
        def log_message(self, *a): pass
    http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
''')


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "fake_server.py"
    script.write_text(FAKE)
    made: list[Engine] = []

    def build(delay: float = 0.5, **spec_extra) -> tuple[Engine, Path]:
        port = free_port()
        marker = tmp_path / f"starts-{port}.txt"
        spec = {"command": [sys.executable, str(script), str(port), str(delay), str(marker)], "ready_timeout": 30,
                "log": str(tmp_path / f"log-{port}"), **spec_extra}
        e = Engine("fake", f"http://127.0.0.1:{port}/v1", spec, state_dir=tmp_path / "engines")
        made.append(e)
        return e, marker

    yield build
    for e in made:
        e.stop()


@pytest.mark.slow
def test_starts_when_down_and_waits_for_ready(fake):
    e, marker = fake(delay=1.0)
    assert not e.up(fresh=True)
    t0 = time.time()
    e.ensure()
    assert time.time() - t0 >= 1.0          # waited through the 503s while "loading"
    assert e.up(fresh=True)
    st = e.state()
    assert st["pid"] and st["ready_after_s"] >= 1.0
    assert marker.read_text().count("start") == 1


@pytest.mark.slow
def test_a_second_ensure_does_not_start_again(fake):
    e, marker = fake(delay=0.05)   # 0.2 -> 0.05: artificial loading window; this test asserts state, not timing (suite-speed 2026-12-21)
    e.ensure()
    e.ensure()
    assert marker.read_text().count("start") == 1


@pytest.mark.slow
def test_concurrent_calls_start_it_once(fake):
    e, marker = fake(delay=1.5)
    other = Engine("fake", e.base_url, e.spec, state_dir=e.state_dir)   # another process's view: same lock file
    errs: list[Exception] = []

    def go(x):
        try:
            x.ensure()
        except Exception as ex:  # noqa: BLE001
            errs.append(ex)
    ts = [threading.Thread(target=go, args=(x,)) for x in (e, other, e)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(40)
    assert not errs
    assert marker.read_text().count("start") == 1


@pytest.mark.slow
def test_stop_ends_it_and_status_says_so(fake):
    e, _ = fake(delay=0.05)   # 0.1 -> 0.05: artificial loading window; this test asserts state, not timing (suite-speed 2026-12-21)
    e.ensure()
    pid = e.state()["pid"]
    assert eng_mod.pid_alive(pid)
    assert e.stop() is True
    assert not eng_mod.pid_alive(pid)
    assert not e.up(fresh=True)
    assert e.stop() is False                # nothing of ours left


@pytest.mark.slow
def test_a_server_that_dies_while_loading_is_an_error(tmp_path):
    port = free_port()
    spec = {"command": [sys.executable, "-c", "import sys; sys.exit(3)"], "ready_timeout": 20, "log": str(tmp_path / "x")}
    e = Engine("dies", f"http://127.0.0.1:{port}/v1", spec, state_dir=tmp_path / "engines")
    with pytest.raises(EngineError, match="exited"):
        e.ensure()


@pytest.mark.slow
def test_ready_timeout(tmp_path, fake):
    e, _ = fake(delay=60)
    e.ready_timeout = 1.5
    with pytest.raises(EngineError, match="not ready"):
        e.ensure()


@pytest.mark.slow
def test_make_llm_attaches_the_engine_and_chat_starts_it(fake, monkeypatch):
    from jevh import llm as llm_mod
    e, marker = fake(delay=0.05)   # 0.2 -> 0.05: artificial loading window; this test asserts state, not timing (suite-speed 2026-12-21)
    prov = {"type": "openai", "base_url": e.base_url, "engine": e.spec}
    monkeypatch.setattr(eng_mod, "STATE_DIR", e.state_dir)
    eng_mod._ENGINES.clear()
    llm = llm_mod.make_llm({"provider": "local", "model": "m"}, {"local": prov})
    assert llm.engine is not None
    seen = {}

    def fake_chat(self, messages, *a, **k):
        seen["up"] = self.engine.up(fresh=True)
        return llm_mod.LLMResult(text="hi", model="m")
    monkeypatch.setattr(llm_mod.OpenAICompat, "_chat", fake_chat)
    assert llm.chat([{"role": "user", "content": "x"}]).text == "hi"
    assert seen["up"] is True
    assert marker.read_text().count("start") == 1
    llm.engine.stop()


def test_no_engine_block_no_engine():
    from jevh import llm as llm_mod
    llm = llm_mod.make_llm({"provider": "p", "model": "m"}, {"p": {"type": "openai", "base_url": "http://127.0.0.1:9/v1"}})
    assert llm.engine is None


LAUNCH = textwrap.dedent('''
    import os, subprocess, sys
    script, port, marker, pidfile = sys.argv[1:5]
    open(marker, "a").write("env " + os.environ.get("JEVH_TEST_ENV", "-") + "\\n")
    p = subprocess.Popen([sys.executable, script, port, "0.3", marker])   # the server outlives this launcher
    open(pidfile, "w").write(str(p.pid))
''')
STOP = "import os, signal, sys; os.kill(int(open(sys.argv[1]).read()), signal.SIGTERM)"


@pytest.mark.slow
def test_launcher_exit_is_not_a_crash_and_stop_command_stops_it(fake, tmp_path):
    (tmp_path / "launch.py").write_text(LAUNCH)
    script = tmp_path / "fake_server.py"
    _, _ = fake()                                   # writes fake_server.py
    port = free_port()
    marker, pidfile = tmp_path / "launched.txt", tmp_path / "server.pid"
    spec = {"command": [sys.executable, str(tmp_path / "launch.py"), str(script), str(port), str(marker), str(pidfile)],
            "launcher": True, "stop_command": [sys.executable, "-c", STOP, str(pidfile)],
            "env": {"JEVH_TEST_ENV": "passed"}, "ready_timeout": 30}
    e = Engine("launched", f"http://127.0.0.1:{port}/v1", spec, state_dir=tmp_path / "engines")
    e.ensure()                                      # the launcher exits 0 at once: wait for the server, no "exited" error
    assert e.up(fresh=True)
    assert "env passed" in marker.read_text()
    e.stop()
    for _ in range(50):
        if not e.up(fresh=True):
            break
        time.sleep(0.1)
    assert not e.up(fresh=True)


@pytest.mark.slow
def test_starting_one_model_stops_the_one_it_swaps_with_and_back(fake):
    a, _ = fake(delay=0.2, swaps_with=["b"])
    b, _ = fake(delay=0.2, swaps_with=["a"])
    a.peers = b.peers = {"a": a, "b": b}.get
    a.ensure()
    assert a.up(fresh=True)
    b.ensure()                                    # b takes a's place: a is stopped first
    assert b.up(fresh=True) and not a.up(fresh=True)
    a.ensure()                                    # and back
    assert a.up(fresh=True) and not b.up(fresh=True)


@pytest.mark.slow
def test_a_start_in_the_background_reports_starting_then_running(fake):
    e, _ = fake(delay=1.0)
    assert e.start_async() is True
    assert e.starting and e.start_async() is False   # one start at a time
    for _ in range(300):
        if not e.starting:
            break
        time.sleep(0.1)
    assert not e.starting and e.up(fresh=True) and e.last_error == ""


def test_ready_field_waits_for_the_json_to_say_loaded(tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    state = {"loaded": False}

    class H(BaseHTTPRequestHandler):           # Strata: 200 at once, {"loaded": false} until the model is in
        def do_GET(self):
            body = json.dumps(state).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/v1"
        e = Engine("s", url, {"command": ["x"], "ready_field": "loaded"}, state_dir=tmp_path)
        assert not e.up(fresh=True)
        state["loaded"] = True
        assert e.up(fresh=True)
        assert Engine("t", url, {"command": ["x"]}, state_dir=tmp_path).up(fresh=True)   # without it, 200 is enough
    finally:
        srv.shutdown()
