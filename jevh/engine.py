"""Model servers the harness starts and stops itself (a provider's `engine:` block).

A local model that takes the whole machine (DeepSeek V4.1 Flash on both GPUs and most of the RAM) should not need a
separate launcher, keeper or terminal window. With an `engine:` block on its provider, the harness starts the server
when a call finds it down, waits until it answers, and records what it started so `paragon engine stop` can end it:

    providers:
      deepseek:
        type: openai
        base_url: http://127.0.0.1:8085/v1
        native_tools: true
        engine:
          command: [C:/llama-bin/b12521/bin/llama-server.exe, -m, C:/models/x-00001-of-00006.gguf, --port, "8085", ...]
          cwd: C:/llama-bin/b12521/bin      # optional (default: the command's folder)
          env: {LLAMA_ARG_THREADS: "20"}    # optional, laid over the harness's environment
          ready_timeout: 900                # seconds a start may take before it counts as failed (default 900)
          health: /health                   # optional: the path that answers 200 once the model is loaded
          ready_field: loaded               # optional: and a field of its JSON that must be true (Strata)
          log: C:/llama-bin/logs/deepseek    # optional: <log>.out.log / <log>.err.log (default: the engines folder)
          stop_first: [http://127.0.0.1:8083]  # optional: servers that must be down before this one starts (they
                                               # hold the same GPUs); a start waits for them, it never stops them
          swaps_with: [strata]              # optional: providers (with engine blocks) this one takes the place of:
                                               # starting it stops them first, so the dashboard can swap models
          model: deepseek-v4.1-flash-coder  # optional: the model id it serves, offered on the Settings page while stopped
          launcher: true                    # optional: the command hands the server off and exits (0 is not a crash)
          stop_command: [strata, launch, --stop, --preset, X]   # optional: how to stop it when the command is a
                                               # launcher that keeps the server in its own job (default: kill the tree)

The server runs detached: a dashboard restart leaves a warm model in place. Its pid and command are kept in
<workspace>/engines/<provider>.json (`paragon engine status`). Starting is serialized per provider across processes
(a lock file), so two workers that find the server down at once start it once.

    paragon engine status [provider]      what each managed engine is doing
    paragon engine start  [provider]      start it now (and wait until it answers)
    paragon engine stop   [provider]      end it (only a process this harness started)
    paragon engine restart [provider]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config import ROOT
from .reach import accepts

STATE_DIR = Path(os.environ.get("JEVH_ENGINE_DIR") or (ROOT / "workspace" / "engines"))
UP_TTL = 20.0        # seconds a "the server answered" result is trusted before asking again
LOCK_STALE = 1800.0  # a start lock older than this belongs to a start that died: taken over


class EngineError(RuntimeError):
    pass


def server_root(base_url: str) -> str:
    u = base_url.rstrip("/")
    return u[:-3] if u.endswith("/v1") else u


def answers(url: str, timeout: float = 3.0, field: str = "") -> bool:
    """The server at `url` answers with HTTP 200 (llama.cpp's /health is 503 while the model loads), and, with `field`,
    its JSON has that field true (Strata's /health is 200 at once and says {"loaded": false} until the model is in)."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if not 200 <= r.status < 300:
                return False
            if not field:
                return True
            return bool(json.loads(r.read().decode("utf-8", "replace")).get(field))
    except (OSError, ValueError, AttributeError, urllib.error.HTTPError):
        return False


def listening(root: str, timeout: float = 2.0) -> bool:
    """Something accepts connections at `root` (any HTTP status, even an error, counts)."""
    try:
        with urllib.request.urlopen(root, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except (OSError, ValueError):
        return False


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/NH", "/FO", "CSV"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return f'"{int(pid)}"' in out
    try:   # a child of ours that has ended stays a zombie, which still answers kill(0), until it is reaped (CI, Linux)
        if os.waitpid(int(pid), os.WNOHANG)[0]:
            return False
    except (ChildProcessError, OSError, ValueError):   # (not our child: kill(0) below decides)
        pass
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


class Engine:
    """One provider's managed server."""

    def __init__(self, name: str, base_url: str, spec: dict[str, Any], state_dir: Path | None = None,
                 peers: Any = None):
        if not spec.get("command"):
            raise EngineError(f"provider '{name}': engine.command is missing")
        self.name = name
        self.base_url = base_url
        self.root = server_root(base_url)
        self.spec = spec
        self.command = [str(c) for c in spec["command"]]
        self.health = self.root + (spec.get("health") or "/health")
        self.ready_timeout = float(spec.get("ready_timeout") or 900)
        self.state_dir = Path(state_dir or STATE_DIR)
        self.state_file = self.state_dir / f"{name}.json"
        self.lock_file = self.state_dir / f"{name}.lock"
        self._up_at = 0.0
        self._mu = threading.Lock()
        self.peers = peers or (lambda name: None)   # provider name -> its Engine (swaps_with), None when it has none
        self.starting = False
        self.last_error = ""

    # -- state ------------------------------------------------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        try:
            return json.loads(self.state_file.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, st: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(st, indent=1), "utf-8")

    def up(self, fresh: bool = False) -> bool:
        if not fresh and time.time() - self._up_at < UP_TTL:
            return True
        ok = answers(self.health, field=str(self.spec.get("ready_field") or ""))
        self._up_at = time.time() if ok else 0.0
        return ok

    def status(self) -> dict[str, Any]:
        st = self.state()
        pid = st.get("pid")
        return {"provider": self.name, "url": self.base_url, "answers": self.up(fresh=True),
                "pid": pid, "ours_running": pid_alive(pid), "started": st.get("started"),
                "ready_after_s": st.get("ready_after_s"), "command": " ".join(st.get("command") or self.command)}

    # -- start / stop -----------------------------------------------------------------------------------------------
    def _lock(self) -> bool:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - self.lock_file.stat().st_mtime > LOCK_STALE:
                    self.lock_file.unlink(missing_ok=True)
                    return self._lock()
            except OSError:
                pass
            return False

    def _unlock(self) -> None:
        try:
            self.lock_file.unlink(missing_ok=True)
        except OSError:
            pass

    def ensure(self, cancel: threading.Event | None = None, say=None) -> None:
        """The server answers when this returns: started here if it was down (or by another process that got the
        start lock first: then this waits for that start). Raises EngineError when it does not come up in time."""
        if self.up():
            return
        with self._mu:
            if self.up(fresh=True):
                return
            if self._lock():
                try:
                    if not self.up(fresh=True):
                        self._start(cancel, say)
                finally:
                    self._unlock()
            else:
                self._wait_ready(None, time.time(), cancel, say, why="another process is starting it")

    def start_async(self) -> bool:
        """Start it in the background (the Settings page's swap): False when it answers already or a start runs."""
        if self.starting or self.up(fresh=True):
            return False
        self.starting, self.last_error = True, ""

        def run():
            try:
                self.ensure()
            except Exception as e:  # noqa: BLE001 - kept for the page to show
                self.last_error = str(e)[:300]
            finally:
                self.starting = False
        threading.Thread(target=run, name=f"engine-{self.name}", daemon=True).start()
        return True

    def _stop_peers(self, cancel, say) -> None:
        """The providers this one swaps with go down first (they hold the same GPUs and RAM)."""
        for name in self.spec.get("swaps_with") or []:
            peer = self.peers(str(name))
            if peer is None or peer is self or not listening(peer.root):
                continue
            if say:
                say(f"stopping {peer.name} to make room for {self.name}")
            peer.stop()
            t0 = time.time()
            while listening(peer.root):
                if time.time() - t0 > 120:
                    raise EngineError(f"{self.name}: {peer.name} ({peer.root}) did not stop; it was not started by this "
                                      f"harness: stop it by hand, then try again")
                if cancel is not None and cancel.is_set():
                    raise EngineError(f"{self.name}: start cancelled")
                time.sleep(2)

    def _start(self, cancel, say) -> None:
        self._stop_peers(cancel, say)
        for other in self.spec.get("stop_first") or []:
            t0 = time.time()
            while listening(str(other)):
                if time.time() - t0 > 60:
                    raise EngineError(f"{self.name}: {other} still holds the machine (engine.stop_first): stop it first")
                if cancel is not None and cancel.is_set():
                    raise EngineError(f"{self.name}: start cancelled")
                time.sleep(2)
        if listening(self.root):
            # something answers on the port but not as healthy: a load in progress (another start) or a stranger
            self._wait_ready(None, time.time(), cancel, say, why="the port is taken; waiting for it to report ready")
            return
        log = Path(self.spec.get("log") or (self.state_dir / self.name))
        log.parent.mkdir(parents=True, exist_ok=True)
        cwd = self.spec.get("cwd") or str(Path(self.command[0]).parent)
        env = {**os.environ, **{str(k): str(v) for k, v in (self.spec.get("env") or {}).items()}}
        kw: dict[str, Any] = {}
        flags = [0]
        if os.name == "nt":
            # its own process group, no window, not killed with the dashboard (a warm model outlives a restart). A
            # launcher gets a hidden console rather than none: Strata's (a PowerShell script) exits 0 having started
            # nothing when it has no console at all (DETACHED_PROCESS), measured 2026-11-18. Breakaway from a job the
            # dashboard may run in, so a hub restart does not end the server; refused by a job that forbids it: then without.
            base = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if not self.spec.get("launcher"):
                base |= getattr(subprocess, "DETACHED_PROCESS", 0)
            flags = [base | 0x01000000, base]   # CREATE_BREAKAWAY_FROM_JOB first
        else:
            kw["start_new_session"] = True
        out = open(f"{log}.out.log", "ab")
        err = open(f"{log}.err.log", "ab")
        try:
            for i, f in enumerate(flags):
                try:
                    proc = subprocess.Popen(self.command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                            stderr=err, **({"creationflags": f} if os.name == "nt" else {}), **kw)
                    break
                except OSError as e:
                    if i == len(flags) - 1:
                        raise EngineError(f"{self.name}: could not start {self.command[0]}: {e}") from e
        finally:
            out.close()
            err.close()
        t0 = time.time()
        self._save({"pid": proc.pid, "command": self.command, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "log": str(log)})
        if say:
            say(f"starting {self.name} (pid {proc.pid}); the first load can take minutes")
        self._wait_ready(proc, t0, cancel, say)
        st = self.state()
        st["ready_after_s"] = round(time.time() - t0, 1)
        self._save(st)

    def _wait_ready(self, proc, t0: float, cancel, say, why: str = "") -> None:
        last_say = time.time()
        while True:
            if self.up(fresh=True):
                return
            if proc is not None and proc.poll() is not None and not (self.spec.get("launcher") and proc.returncode == 0):
                raise EngineError(f"{self.name}: the server exited ({proc.returncode}) while loading; see "
                                  f"{self.state().get('log', '')}.err.log")
            if time.time() - t0 > self.ready_timeout:
                raise EngineError(f"{self.name}: not ready after {self.ready_timeout:.0f} s" + (f" ({why})" if why else ""))
            if cancel is not None and cancel.is_set():
                raise EngineError(f"{self.name}: start cancelled (the server keeps loading)")
            if say and time.time() - last_say > 60:
                say(f"{self.name} still loading ({time.time() - t0:.0f} s)")
                last_say = time.time()
            time.sleep(2)

    def stop(self) -> bool:
        """End the process this harness started (and what it started). A server started some other way is left alone."""
        st = self.state()
        pid = st.get("pid")
        if self.spec.get("stop_command"):   # a launcher that owns its server (Strata's job object refuses taskkill)
            subprocess.run([str(c) for c in self.spec["stop_command"]], capture_output=True, timeout=300,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
            for _ in range(60):
                if not listening(self.root):
                    break
                time.sleep(1)
            self._up_at = 0.0
            st.update(stopped=time.strftime("%Y-%m-%d %H:%M:%S"), pid=None)
            self._save(st)
            return True
        if not pid_alive(pid):
            return False
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            import signal
            try:
                os.killpg(int(pid), signal.SIGTERM)
            except (OSError, ValueError):
                pass
        for _ in range(30):
            if not pid_alive(pid):
                break
            time.sleep(1)
        self._up_at = 0.0
        st["stopped"] = time.strftime("%Y-%m-%d %H:%M:%S")
        st["pid"] = None
        self._save(st)
        return True


_ENGINES: dict[tuple[str, str], Engine] = {}
_ENGINES_MU = threading.Lock()


def for_provider(name: str, prov: dict[str, Any], providers: dict[str, Any] | None = None) -> Engine | None:
    """The managed engine of provider `name` (one per process), None when it has no engine block. `providers` (the
    config's) lets it stop the providers it swaps with."""
    spec = prov.get("engine")
    if not spec:
        return None
    key = (name, json.dumps(spec, sort_keys=True, default=str))
    with _ENGINES_MU:
        eng = _ENGINES.get(key)
        if eng is None:
            eng = _ENGINES[key] = Engine(name, prov["base_url"], spec)
    if providers is not None:
        eng.peers = lambda n: for_provider(n, providers[n], providers) if (providers.get(n) or {}).get("engine") else None
    return eng


def statuses(providers: dict[str, Any]) -> list[dict[str, Any]]:
    """Every engine provider's state for the Settings page: running, starting, stopped (with the last start's error)."""
    engines = [(n, for_provider(n, p, providers)) for n, p in providers.items() if (p or {}).get("engine")]
    engines = [(n, eng) for n, eng in engines if eng is not None]

    def one(item: tuple[str, Engine]) -> dict[str, Any]:
        n, eng = item
        state = "starting" if eng.starting else "running" if accepts(eng.health) and eng.up(fresh=True) else "stopped"
        return {"provider": n, "model": str(eng.spec.get("model") or ""), "state": state, "error": eng.last_error}
    if not engines:
        return []
    with ThreadPoolExecutor(max_workers=len(engines)) as ex:   # (one that hangs must not hold up the others)
        return list(ex.map(one, engines))


# -- paragon engine ----------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    from .config import load_config
    ap = argparse.ArgumentParser(prog="paragon engine", description="model servers the harness starts itself (a provider's engine: block)")
    ap.add_argument("action", choices=["status", "start", "stop", "restart"], nargs="?", default="status")
    ap.add_argument("provider", nargs="?", help="default: every provider with an engine block")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    print(f"(engine state: {STATE_DIR})")
    names =[a.provider] if a.provider else [n for n, p in cfg.providers.items() if (p or {}).get("engine")]
    if not names:
        print("no provider has an engine: block (see jevh/engine.py)")
        return 1
    code = 0
    for n in names:
        prov = cfg.providers.get(n)
        if not prov or not prov.get("engine"):
            print(f"{n}: no such provider with an engine: block")
            code = 1
            continue
        eng = for_provider(n, prov, cfg.providers)
        try:
            if a.action in ("stop", "restart"):
                print(f"{n}: " + ("stopped" if eng.stop() else "nothing of ours was running"))
            if a.action in ("start", "restart"):
                t0 = time.time()
                eng.ensure(say=lambda m: print(f"{n}: {m}", flush=True))
                print(f"{n}: answers ({time.time() - t0:.0f} s)")
            if a.action == "status":
                s = eng.status()
                print(f"{n}: {'answers' if s['answers'] else 'down'} at {s['url']}; pid {s['pid'] or '-'} "
                      f"({'running' if s['ours_running'] else 'not running'}), started {s['started'] or '-'}, "
                      f"ready after {s['ready_after_s'] or '-'} s\n    {s['command']}")
        except EngineError as e:
            print(f"{n}: {e}")
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
