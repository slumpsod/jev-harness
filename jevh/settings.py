"""The dashboard's Settings page: the few choices people actually change, without editing YAML.

    Model         which model every assistant runs on (models.strong); "each assistant's own" leaves it to their files
    Quick model   the model easy tasks go to (models.fast); "off" always uses the main one
    Web search    DuckDuckGo, SearXNG (your server's address) or Brave Search (an API key); `Test` tries it first
    Thinking      how much the model thinks before it answers: auto (the model's own default), none, low, medium, high.
                  Chosen in the chat bar, not on the Settings page: saved at once, even while a turn runs (save_thinking)
    Jev           full (the System One model makes every decision) or light (UNVERIFIED: a small model that runs on a
                  CPU makes the decisions it is good at; the rest go to the task's model, or are skipped: jevh/light.py)
    Enhance       whether the message gets one look from the task's model before the worker starts (jevh/enhance.py):
                  on, the worker is asked to do a clearer request; off (the default), your words go to it as typed.
                  Chosen in the chat bar, saved at once, even while a turn runs (save_enhance)
    Chat glass    how see-through the desktop app's orb chat is (appearance.orb_glass, 0 solid to 100): saved at once,
                  on every computer signed in to this hub (the orb's chat page reads it with the conversation's state)
    Limits        how long a Blueprint team or a Calendar task may run (blueprint/calendar.timeout_minutes), how many steps
                  an assistant gets (limits.max_steps; a team's workers: blueprint.max_steps; "each assistant's own" is the
                  persona's max_steps) and how long one piece of code may run (limits.repl_timeout). Used from the next
                  run, without a restart
    Chat hotkey   the keys that show and hide the orb's chat from anywhere (appearance.orb_hotkey, "" for none;
                  jevh/hotkey.py): saved at once, like the glass; each computer's app registers it

They are saved in `<workspace>/settings.yaml`, which jevh/config.py lays over every other config file, so a choice made in the
tab wins and `config.yaml` / `config.local.yaml` (with their comments) are never rewritten. Delete the file, or press Reset,
to go back to what the config files say. Only the sections in config.SETTINGS_KEYS are read from it.

A value of null in it removes what the files below it set (that is how "each assistant's own" and "off" are saved).
The file may hold a Brave key, so it is created readable by you only, and the key is never sent back to the page.
"""
from __future__ import annotations

import functools
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

from . import enhance
from . import hotkey
from . import light
from .llm import THINKING_LEVELS, thinking_level
from .reach import accepts
from .config import SETTINGS_FILE, Config, load_config, read_settings
from .tools import web

ORB_GLASS = 10   # the chat's glass when nothing is saved (jevh/orb_chat_art.GLASS: the look it was made with)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}   # the servers whose models are listed (a cloud provider is never probed)
DISCOVER_TTL = 10.0
_discovered: dict[str, tuple[float, list[dict]]] = {}
_lock = threading.Lock()
_saving = threading.RLock()   # one save at a time: each reads settings.yaml, changes a part and writes it all back


def _one_at_a_time(fn):
    """Saves run in turn. Live: six quick clicks on the Enhance chip sent six saves at once; two writers each kept the
    layer they read (one change lost) and a replace while another held the file failed on Windows (WinError 5)."""

    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        with _saving:
            return fn(*args, **kwargs)
    return run


class SettingsError(ValueError):
    """A choice that cannot be saved; the message says what to change."""


def path(cfg: Config) -> Path:
    return Path(cfg.workspace) / SETTINGS_FILE


# -- what is set now --------------------------------------------------------------------------------------------------

def _model_text(block: Any) -> str:
    return f"{block['provider']}:{block['model']}" if isinstance(block, dict) and block.get("provider") and block.get("model") else ""


def view(cfg: Config) -> dict[str, Any]:
    """What the tab shows: the effective choices (config files and saved settings together) and where they are saved."""
    s = cfg.raw.get("search") or {}
    return {"model": _model_text(cfg.models.get("strong")), "fast": _model_text(cfg.models.get("fast")),
            "search": {"provider": str(s.get("provider") or "duckduckgo"), "searxng_url": str(s.get("searxng_url") or ""),
                       "brave_key": bool(s.get("brave_api_key") or os.environ.get("BRAVE_SEARCH_API_KEY"))},
            "appearance": appearance(cfg), "jev": jev_view(cfg), "thinking": thinking_level(cfg.raw),
            "enhance": enhance_view(cfg), "limits": limits_view(cfg),
            "file": str(path(cfg)), "saved": path(cfg).is_file()}


# -- limits: time and steps (the Limits card) -------------------------------------------------------------------------
# key on the page -> (config section, key, what it is called, lowest, highest, None allowed: "each assistant's own")
LIMITS = {"team_minutes": ("blueprint", "timeout_minutes", "Team time limit", 5, 24 * 60, False),
          "team_steps": ("blueprint", "max_steps", "Team worker steps", 10, 5000, True),
          "calendar_minutes": ("calendar", "timeout_minutes", "Calendar task time limit", 5, 24 * 60, False),
          "steps": ("limits", "max_steps", "Assistant steps", 10, 5000, True),
          "code_minutes": ("limits", "repl_timeout", "Code time limit", 1, 24 * 60, False)}
LIMIT_DEFAULTS = {"team_minutes": 60, "calendar_minutes": 60, "code_minutes": 30}


def limits_view(cfg: Config) -> dict[str, int | None]:
    """The limits in force: minutes, or steps (None: each assistant's own max_steps)."""
    out: dict[str, int | None] = {}
    for key, (sec, name, _what, _lo, _hi, _none) in LIMITS.items():
        v = (cfg.raw.get(sec) or {}).get(name)
        if key == "code_minutes":
            v = round(float(v) / 60) if v else LIMIT_DEFAULTS[key]
        out[key] = int(v) if v not in (None, "") else LIMIT_DEFAULTS.get(key)
    return out


def _clean_limits(layer: dict[str, Any], given: dict[str, Any]) -> None:
    """Lay the chosen limits into the settings layer (SettingsError for a value out of range)."""
    for key, v in given.items():
        if key not in LIMITS:
            raise SettingsError(f"unknown limit: {key}")
        sec, name, what, lo, hi, none_ok = LIMITS[key]
        if v in (None, "", "own"):
            if not none_ok:
                raise SettingsError(f"{what}: choose a number")
            value = None
        else:
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise SettingsError(f"{what}: {v!r} is not a number") from None
            if not lo <= n <= hi:
                raise SettingsError(f"{what}: choose between {lo} and {hi}")
            value = n * 60 if key == "code_minutes" else n
        part = dict(layer.get(sec) or {}) if isinstance(layer.get(sec), dict) else {}
        part[name] = value             # (None is saved as null: what the config files set is removed)
        layer[sec] = part


def jev_view(cfg: Config) -> dict[str, str]:
    """{mode: full|light|none, checks: worker|off}: light Jev or none and where its handed-off decisions go (jevh/light.py)."""
    s = light.settings(cfg.jev)
    return {"mode": s["mode"], "checks": s["checks"]}


def enhance_view(cfg: Config) -> dict[str, bool]:
    """Whether the enhancer looks at the next message (jevh/enhance.py): off unless a config file or this file says on."""
    return {"enabled": bool(enhance.settings(cfg.raw)["enabled"])}


def appearance(cfg: Config) -> dict[str, Any]:
    """How the desktop app looks and is called up: {orb_glass: 0..100, orb_hotkey: "Alt+Win+J" or "" for none}."""
    a = cfg.raw.get("appearance") or {}
    a = a if isinstance(a, dict) else {}
    try:
        glass = int(a.get("orb_glass", ORB_GLASS))
    except (TypeError, ValueError):
        glass = ORB_GLASS
    try:
        key = hotkey.normalize(a.get("orb_hotkey", hotkey.DEFAULT))
    except hotkey.HotkeyError:   # (written by hand, and wrong: the default rather than none)
        key = hotkey.DEFAULT
    return {"orb_glass": min(100, max(0, glass)), "orb_hotkey": key}


def providers_view() -> list[dict[str, str]]:
    return [{"id": k, "label": v["label"], "needs": v["needs"], "help": v["help"]} for k, v in web.PROVIDERS.items()]


# -- which models can be picked ---------------------------------------------------------------------------------------

def _is_local(url: str) -> bool:
    return (urllib.parse.urlparse(str(url)).hostname or "") in LOCAL_HOSTS


def _get(url: str, timeout: float) -> Any:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _discover(name: str, prov: dict[str, Any], timeout: float) -> list[dict]:
    """The models one local server offers: LM Studio's downloaded LLMs (which are loaded), or what an OpenAI-style server
    (llama.cpp, vLLM) lists. [] when it does not answer."""
    base = str(prov.get("base_url") or "").rstrip("/")
    if not accepts(base):
        return []
    try:
        if prov.get("exclusive"):   # LM Studio: its own list says which are loaded
            root = base[:-3] if base.endswith("/v1") else base
            models = _get(f"{root}/api/v1/models", timeout).get("models", [])
            return [{"value": f"{name}:{m['key']}", "label": m["key"], "group": name,
                     "loaded": bool(m.get("loaded_instances"))} for m in models if m.get("type", "llm") == "llm" and m.get("key")]
        return [{"value": f"{name}:{m['id']}", "label": m["id"], "group": name, "loaded": None}
                for m in _get(f"{base}/models", timeout).get("data", []) if isinstance(m, dict) and m.get("id")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def model_options(cfg: Config, timeout: float = 2.0, fresh: bool = False) -> dict[str, Any]:
    """{models: [{value: "provider:model", label, group, loaded}], down: [providers that did not answer]}. Only servers on
    this machine are asked (a cloud provider is not probed); anything else can be typed in as provider:model."""
    wanted = {n: p for n, p in cfg.providers.items() if p.get("type") == "openai" and _is_local(p.get("base_url", ""))}
    now = time.monotonic()
    out: list[dict] = []
    todo = []
    with _lock:
        for n, p in wanted.items():
            hit = _discovered.get(f"{n}|{p.get('base_url')}")
            if hit and not fresh and now - hit[0] < DISCOVER_TTL:
                out += hit[1]
            else:
                todo.append((n, p))
    if todo:
        with ThreadPoolExecutor(max_workers=len(todo)) as ex:
            found = list(ex.map(lambda np: _discover(np[0], np[1], timeout), todo))
        with _lock:
            for (n, p), models in zip(todo, found):
                _discovered[f"{n}|{p.get('base_url')}"] = (now, models)
        for models in found:
            out += models
    have = {m["group"] for m in out}
    for n, p in wanted.items():   # a server the harness starts itself (engine: block): running, or offered to start
        model = str((p.get("engine") or {}).get("model") or "")
        if not p.get("engine"):
            continue
        for m in out:
            if m["group"] == n:
                m["loaded"] = True
        if n not in have and model:
            out.append({"value": f"{n}:{model}", "label": model, "group": n, "loaded": False, "starts": True})
            have.add(n)
    return {"models": out, "down": [n for n in wanted if n not in have]}


def start_chosen(cfg: Config) -> str | None:
    """After a save: when the main model's server is one the harness starts (engine: block) and it is down, start it
    now in the background (stopping the ones it swaps with), so the swap happens on Save, not on the next message.
    -> the provider being started, or None."""
    block = cfg.models.get("strong")
    if not isinstance(block, dict):
        return None
    prov = cfg.providers.get(str(block.get("provider") or "")) or {}
    if not prov.get("engine"):
        return None
    from .engine import for_provider
    eng = for_provider(block["provider"], prov, cfg.providers)
    with _lock:
        _discovered.clear()   # the list changes as the servers swap
    return block["provider"] if eng is not None and eng.start_async() else None


# -- saving -----------------------------------------------------------------------------------------------------------

def _parse_model(cfg: Config, text: Any, what: str) -> dict[str, str] | None:
    """"provider:model" -> {provider, model}; "" -> None (leave it to the files). The provider must be one in the config."""
    text = str(text or "").strip()
    if not text:
        return None
    provider, _, model = text.partition(":")
    if provider not in cfg.providers or not model.strip():
        raise SettingsError(f"{what}: write it as provider:model, with a provider from "
                            f"{', '.join(cfg.providers)} (for example {next(iter(cfg.providers), 'lmstudio')}:qwen3.8-27b)")
    if len(model) > 200 or re.search(r"[\s\x00-\x1f]", model):
        raise SettingsError(f"{what}: that is not a model name")
    return {"provider": provider, "model": model}


def _clean_search(current: dict[str, Any], given: dict[str, Any]) -> dict[str, str]:
    provider = str(given.get("provider") or "").strip().lower()
    if provider not in web.PROVIDERS:
        raise SettingsError(f"Web search: choose one of {', '.join(web.PROVIDERS)}")
    out = {"provider": provider}
    url = str(given.get("searxng_url", current.get("searxng_url", "")) or "").strip().rstrip("/")
    if url and not re.fullmatch(r"https?://[^\s/]+[^\s]*", url):
        raise SettingsError("SearXNG address: write it as http://host:port")
    if provider == "searxng" and not url:
        raise SettingsError("SearXNG needs its server address (http://host:port)")
    if url:
        out["searxng_url"] = url
    key = given.get("brave_api_key")   # None: keep the saved key, "": remove it, text: replace it
    key = current.get("brave_api_key", "") if key is None else str(key).strip()
    if re.search(r"[\s\x00-\x1f]", key) or len(key) > 300:
        raise SettingsError("Brave API key: that does not look like a key")
    if provider == "brave" and not key and not os.environ.get("BRAVE_SEARCH_API_KEY"):
        raise SettingsError("Brave Search needs an API key")
    if key:
        out["brave_api_key"] = key
    return out


def _clean_jev(current: dict[str, Any], given: dict[str, Any]) -> dict[str, Any]:
    """Only jev.mode and jev.light.checks are the tab's: the addresses and backends stay in the config files."""
    out = {k: v for k, v in current.items() if k in ("mode", "light")}
    if "mode" in given:
        mode = str(given["mode"] or "").strip().lower()
        if mode not in ("full", "light", "none"):
            raise SettingsError("Jev: choose full, light or none")
        out["mode"] = mode
    if "checks" in given:
        checks = str(given["checks"] or "").strip().lower()
        if checks not in ("worker", "off"):
            raise SettingsError("Light Jev's other checks: choose worker or off")
        out["light"] = {"checks": checks}
    return out


def _clean_enhance(current: Any, given: Any) -> dict[str, bool]:
    """The enhancer's toggle as {enabled: bool} (jevh/enhance.py): on/off as a word or a real boolean."""
    if isinstance(given, str):
        level = given.strip().lower()
        if level not in ("on", "off", "true", "false", "1", "0", "yes", "no"):
            raise SettingsError("Enhance: choose on or off")
        given = level in ("on", "true", "1", "yes")
    return {**(current if isinstance(current, dict) else {}), "enabled": bool(given)}


@_one_at_a_time
def save(cfg: Config, change: dict[str, Any]) -> dict[str, Any]:
    """Validate `change` ({model?, fast?, thinking?, search?: {provider, searxng_url?, brave_api_key?}, jev?: {mode?, checks?}}), write it into the settings
    file (keeping what was saved before for the parts not mentioned), and load it into `cfg`. -> view(cfg).
    SettingsError, with nothing written, when a choice cannot be saved."""
    layer = read_settings(cfg.workspace)
    models = dict(layer.get("models") or {})
    for key, tier, what in (("model", "strong", "Model"), ("fast", "fast", "Quick model")):
        if key in change:
            models[tier] = _parse_model(cfg, change[key], what)   # None: saved as null, which removes what the files set
    if models:
        layer["models"] = models
    if isinstance(change.get("search"), dict):
        layer["search"] = _clean_search(layer.get("search") or {}, change["search"])
    if isinstance(change.get("jev"), dict):
        layer["jev"] = _clean_jev(layer.get("jev") if isinstance(layer.get("jev"), dict) else {}, change["jev"])
    if "thinking" in change:
        level = str(change["thinking"] or "auto").strip().lower()
        if level not in THINKING_LEVELS:
            raise SettingsError(f"Thinking: choose one of {', '.join(THINKING_LEVELS)}")
        layer["thinking"] = {"level": level}
    if "enhance" in change:
        layer["enhance"] = _clean_enhance(layer.get("enhance"), change["enhance"])
    if isinstance(change.get("limits"), dict):
        _clean_limits(layer, change["limits"])
    unknown = set(change) - {"model", "fast", "search", "jev", "thinking", "enhance", "limits"}
    if unknown:
        raise SettingsError(f"unknown setting: {', '.join(sorted(unknown))}")
    _write(path(cfg), layer)
    reload(cfg)
    return view(cfg)


@_one_at_a_time
def save_appearance(cfg: Config, change: dict[str, Any]) -> dict[str, Any]:
    """Save how the app looks and is called up ({orb_glass: 0..100} and/or {orb_hotkey: "Alt+Win+J" | ""}) at once:
    it changes no model, so it needs no Save and no idle hub. -> appearance(cfg)."""
    unknown = set(change) - {"orb_glass", "orb_hotkey"}
    if unknown or not change:
        raise SettingsError(f"unknown setting: {', '.join(sorted(unknown)) or '(none)'}")
    new: dict[str, Any] = {}
    if "orb_glass" in change:
        glass = change["orb_glass"]
        if isinstance(glass, bool) or not isinstance(glass, (int, float)) or not 0 <= glass <= 100:
            raise SettingsError("Chat glass: a number from 0 to 100")
        new["orb_glass"] = round(glass)
    if "orb_hotkey" in change:
        if change["orb_hotkey"] is not None and not isinstance(change["orb_hotkey"], str):
            raise SettingsError("Chat hotkey: keys written like Alt+Win+J")
        try:
            new["orb_hotkey"] = hotkey.normalize(change["orb_hotkey"])
        except hotkey.HotkeyError as e:
            raise SettingsError(f"Chat hotkey: {e}") from None
    layer = read_settings(cfg.workspace)
    layer["appearance"] = {**(layer.get("appearance") if isinstance(layer.get("appearance"), dict) else {}), **new}
    _write(path(cfg), layer)
    reload(cfg)
    return appearance(cfg)


@_one_at_a_time
def save_thinking(cfg: Config, level: Any) -> str:
    """Save the thinking level at once (the chat bar's picker): it changes no model, only what the next client asks of it,
    so it needs no Save and no idle hub. -> the level."""
    level = str(level or "auto").strip().lower()
    if level not in THINKING_LEVELS:
        raise SettingsError(f"Thinking: choose one of {', '.join(THINKING_LEVELS)}")
    layer = read_settings(cfg.workspace)
    layer["thinking"] = {"level": level}
    _write(path(cfg), layer)
    reload(cfg)
    return thinking_level(cfg.raw)


@_one_at_a_time
def save_enhance(cfg: Config, enabled: Any) -> bool:
    """Save the enhancer's toggle at once (the chat bar's chip, `paragon --enhance`, /enhance on|off): it changes no model
    and starts nothing, so it needs no Save and no idle hub - the next message is what it applies to. -> the new state."""
    layer = read_settings(cfg.workspace)
    layer["enhance"] = _clean_enhance(layer.get("enhance"), enabled)
    _write(path(cfg), layer)
    reload(cfg)
    return bool(enhance.settings(cfg.raw)["enabled"])


def enhance_enabled(cfg: Config) -> bool:
    with _saving:   # (not halfway through a save)
        return bool(enhance.settings(cfg.raw)["enabled"])


@_one_at_a_time
def reset(cfg: Config) -> dict[str, Any]:
    """Forget every saved choice: the config files say what is used again."""
    try:
        path(cfg).unlink()
    except FileNotFoundError:
        pass
    reload(cfg)
    return view(cfg)


def _write(target: Path, layer: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("# Saved by the dashboard's Settings page (jevh/settings.py); laid over every config file. Delete it to go back.\n")
            yaml.safe_dump(layer, f, sort_keys=False, allow_unicode=True)
        try:
            os.chmod(tmp, 0o600)   # (it can hold an API key; on Windows this only drops the read-only flag)
        except OSError:
            pass
        for attempt in range(10):
            try:
                os.replace(tmp, target)
                break
            except PermissionError:   # (Windows: a reader has the file open for a moment)
                if attempt == 9:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def reload(cfg: Config) -> None:
    """Load the files again into `cfg`, but only the sections the tab manages: a harness running on this Config sees the new
    models and search choice (it reads cfg.models and cfg.raw['search'] when it builds a model client or a worker's
    environment). Everything else in `cfg` stays as it is."""
    fresh = load_config(cfg.source, settings_dir=cfg.workspace)   # (the folder save() wrote to)
    cfg.models = fresh.models
    cfg.jev = fresh.jev
    cfg.limits = fresh.limits
    for key in ("models", "search", "appearance", "jev", "thinking", "enhance", "blueprint", "calendar", "limits"):
        if fresh.raw.get(key) is None:
            cfg.raw.pop(key, None)
        else:
            cfg.raw[key] = fresh.raw[key]


# -- trying a search choice before it is saved ------------------------------------------------------------------------

def test_search(cfg: Config, given: dict[str, Any]) -> dict[str, Any]:
    """Run one real search with the choice as it is on the page (a key left blank is the saved one). -> {ok, count, first,
    seconds} or {ok: False, error}."""
    try:
        cleaned = _clean_search(cfg.raw.get("search") or {}, given)
    except SettingsError as e:
        return {"ok": False, "error": str(e)}
    started = time.monotonic()
    try:
        hits = web.search_with(web.search_env(cleaned), "open source language models", 3)
    except web.SearchError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001 - a test must say what went wrong, whatever it was
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
    took = round(time.monotonic() - started, 1)
    if not hits:
        return {"ok": False, "error": "The search worked but found nothing for the test query.", "seconds": took}
    return {"ok": True, "count": len(hits), "first": hits[0]["title"][:120], "seconds": took}
