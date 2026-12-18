"""evals/_preflight.py: a bench names the model it will use and stops at once when that endpoint does not answer."""
import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))

import _preflight  # noqa: E402


@pytest.fixture
def endpoint():
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if seen[-1].get("model") == "broken":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"boom")
                return
            body = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1", seen
    srv.shutdown()


def use(cfg, url, model="tiny"):
    cfg.providers = {**cfg.providers, "fake": {"type": "openai", "base_url": url}}
    cfg.models = {"strong": {"provider": "fake", "model": model}}
    return cfg


def test_it_names_the_model_and_sends_one_tiny_request(cfg, endpoint):
    url, seen = endpoint
    said = []
    ts = _preflight.preflight(use(cfg, url), say=said.append)
    assert [t.model for t in ts] == ["tiny"] and len(seen) == 1 and seen[0]["max_tokens"] <= 16
    assert any("fake/tiny" in s and url in s for s in said)


def test_a_dead_endpoint_stops_the_run_before_any_case(cfg):
    said = []
    code = _preflight.run(use(cfg, "http://127.0.0.1:9/v1"), SimpleNamespace(no_preflight=False), 3, said.append)
    assert code == 2 and "PREFLIGHT FAILED" in said[-1] and "config.local.yaml" in said[-1]


def test_an_endpoint_that_errors_is_named(cfg, endpoint):
    url, _ = endpoint
    said = []
    assert _preflight.run(use(cfg, url, "broken"), SimpleNamespace(), 3, said.append) == 2
    assert "HTTP 500" in said[-1]


def test_no_preflight_skips_the_request(cfg, endpoint):
    url, seen = endpoint
    assert _preflight.run(use(cfg, url), SimpleNamespace(no_preflight=True), say=lambda s: None) == 0 and not seen


def test_an_unknown_provider_is_reported(cfg):
    cfg.models = {"strong": {"provider": "nope", "model": "x"}}
    with pytest.raises(_preflight.PreflightError, match="nope"):
        _preflight.targets(cfg)


def _load(name):
    spec = importlib.util.spec_from_file_location("bench_" + name, ROOT / "evals" / "bench" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("bench", ["blueprint", "calendar"])
def test_the_benches_stop_on_a_dead_model_and_take_no_preflight(bench, cfg, endpoint, monkeypatch, capsys, tmp_path):
    mod = _load(bench)
    use(cfg, "http://127.0.0.1:9/v1")
    cfg.workspace = tmp_path / "bench" / "ws"      # (the bench removes the folder above it)
    monkeypatch.setattr(mod, "fresh_cfg", lambda base: cfg)
    ran = []
    for stage in ("run_stage", "timer", "stop_and_limit", "one_task", "tool_case", "compose_case", "arm_case"):
        if hasattr(mod, stage):
            monkeypatch.setattr(mod, stage, lambda *a, **k: ran.append(1) or [])
    assert mod.main(["--stage", "all"]) == 2 and not ran
    assert "PREFLIGHT FAILED" in capsys.readouterr().out
    url, _ = endpoint
    use(cfg, url)
    assert mod.main(["--stage", "all", "--repeat", "0", "--out", str(tmp_path / "o")]) in (0, 1)
    assert "answers" in capsys.readouterr().out
