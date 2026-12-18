"""Before a live bench spends an hour: which model will it use, and does that endpoint answer?

A bench run from a worktree used to fall back to config.yaml's defaults when the git-ignored config.local.yaml was not
there, and every task "failed" in 43 s against a server that was not running. `preflight(cfg)` prints the model(s) the
bench will use and sends each endpoint one tiny request; if one does not answer it raises `PreflightError`, and
`run(cfg, args)` turns that into a message and exit code 2 before any case starts.

It talks to the endpoint directly (never through the harness's engine), so it never starts or restarts a model server.

Usage in a bench:

    ap.add_argument("--no-preflight", action="store_true", help="skip the model check")
    ...
    if (code := _preflight.run(cfg, a)): return code
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class PreflightError(RuntimeError):
    pass


@dataclass
class Target:
    tier: str
    provider: str
    model: str
    base_url: str | None
    kind: str
    api_key_env: str | None = None

    def label(self) -> str:
        return f"{self.tier}: {self.provider}/{self.model}" + (f" at {self.base_url}" if self.base_url else "")


def targets(cfg) -> list[Target]:
    """The models a turn would use: the default persona's model with config models.strong laid over it (as the harness
    does, jevh/orchestrator.py _model_cfg), and models.fast when there is one."""
    from jevh.personas import load_personas
    personas = load_personas(cfg.personas_dirs)
    persona = personas.get(cfg.default_persona) or next(iter(personas.values()))
    blocks = {"strong": {**{k: v for k, v in persona.model.items() if k != "fallback"}, **(cfg.models.get("strong") or {})}}
    if cfg.models.get("fast"):
        blocks["fast"] = dict(cfg.models["fast"])
    out = []
    for tier, b in blocks.items():
        prov = cfg.providers.get(b.get("provider"))
        if prov is None:
            raise PreflightError(f"{tier} model names provider '{b.get('provider')}', which config.yaml does not define")
        out.append(Target(tier, b["provider"], str(b.get("model", "")), prov.get("base_url"), prov.get("type", "openai"),
                          prov.get("api_key_env")))
    return out


def probe(t: Target, timeout: float = 30.0) -> str:
    """One tiny chat request. Returns the reply text (may be empty for a thinking model), or raises PreflightError."""
    if t.kind != "openai" or not t.base_url:
        return ""   # (a hosted API: not probed, it costs money and has no local server to be missing)
    body = json.dumps({"model": t.model, "messages": [{"role": "user", "content": "Reply with the single word: ok"}],
                       "max_tokens": 8, "temperature": 0}).encode()
    headers = {"Content-Type": "application/json"}
    if t.api_key_env and os.environ.get(t.api_key_env):
        headers["Authorization"] = "Bearer " + os.environ[t.api_key_env]
    req = urllib.request.Request(t.base_url.rstrip("/") + "/chat/completions", data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise PreflightError(f"{t.label()} answered HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PreflightError(f"{t.label()} did not answer ({getattr(e, 'reason', e)}). Is the server running, and is "
                             "config.local.yaml / workspace/settings.yaml present in this checkout (they are git-ignored, "
                             "so a worktree needs its own copy)?") from e
    try:
        return str(data["choices"][0]["message"].get("content") or "")
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise PreflightError(f"{t.label()} answered, but not like a chat endpoint: {str(data)[:200]}") from e


def preflight(cfg, timeout: float = 30.0, say=print) -> list[Target]:
    ts = targets(cfg)
    for t in ts:
        say(f"bench model - {t.label()}")
        probe(t, timeout)
        say("  answers")
    return ts


def run(cfg, args, timeout: float = 30.0, say=print) -> int:
    """0 to go on, 2 to stop (the message is printed). `--no-preflight` skips it."""
    if getattr(args, "no_preflight", False):
        say("preflight skipped (--no-preflight)")
        return 0
    try:
        preflight(cfg, timeout, say)
    except PreflightError as e:
        say(f"PREFLIGHT FAILED: {e}\nNo case was run. Fix the model, or pass --no-preflight.")
        return 2
    return 0
