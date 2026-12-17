"""Blueprints: workflows of assistants drawn as a node graph, run as a team in one session. A blueprint is nodes
(assistants, or saved blueprints used as one node - a block) wired into an order: each node works when the nodes wired
into it have, and sees what they produced. The dashboard's Blueprint page draws the graph, lets you place assistants,
attach a description to each one, wire them, save a workflow or a team as a block, and run it with a request.

workspace/blueprint.db
  blueprints  one per workflow: its name, description, the nodes and edges as JSON, whether it is saved as a block
  runs        one per run: the request, when it started and finished, how it went, the session it ran in (History and
              Review have it like any other session) and what each node did

A run is a team at work: one fresh Harness and session, and each node is a turn of that session, pinned to its
assistant (or routed by Jev when it has none). A node sees the request, its own description and the answers of the
nodes wired into it. A block node runs the blueprint it points at, in the same session, and hands its answer on like
any other node. Nobody is there to answer, so a worker that asks the user something is told to use its best judgement.
A graph that loops back on itself is refused at save time. Runs go one at a time; the page can stop one.

    paragon blueprint                                # the blueprints
    paragon blueprint show 1                         # its nodes and wires
    paragon blueprint run 1 "ship the landing page"  # run it now, here
    paragon blueprint runs 1                         # what its runs did
    paragon blueprint rm 1

Settings (config.yaml `blueprint:`): see there. NOT VERIFIED on live models yet.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import store

DEFAULTS = {"timeout_minutes": 60, "keep_runs": 30, "max_blueprints": 60, "max_nodes": 30, "answer_cap": 2000,
            "context_cap": 8000}
NAME_CAP, DESC_CAP, TITLE_CAP, ANSWER_CAP = 80, 4000, 80, 6000
MAX_EDGES = 120
NOBODY = ("(this is a blueprint run and nobody is here to answer: use your best judgement; if you really cannot go on "
          "without something from them, finish and say what you need)")
KINDS = ("agent", "block")


def settings(raw: dict | None) -> dict:
    return {**DEFAULTS, **((raw or {}).get("blueprint") or {})}


def default_path() -> Path:
    """The store for this process: JEVH_BLUEPRINT_DB (set by the harness for worker REPLs), else the workspace's."""
    if os.environ.get("JEVH_BLUEPRINT_DB"):
        return Path(os.environ["JEVH_BLUEPRINT_DB"])
    from .config import load_config
    return load_config().workspace / "blueprint.db"


def worker_env(cfg) -> dict[str, str]:
    """Where the blueprints live, as an environment for a worker's REPL (the harness adds it to each
    worker's own, not the process's: Harness.tool_env)."""
    return {"JEVH_BLUEPRINT_DB": str(cfg.workspace / "blueprint.db")}


class BlueprintError(ValueError):
    """Something the user can fix: a graph that does not wire up, a blueprint that is not there. Its text is shown."""


def ago(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return "never"
    s = max(0.0, (now or time.time()) - ts)
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= size:
            return f"{int(s // size)}{unit} ago"
    return "just now"


# ---------------------------------------------------------------- the graph

def _norm_nodes(raw: Any) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise BlueprintError("a blueprint needs at least one node")
    if len(raw) > 40:
        raise BlueprintError(f"a blueprint holds at most 40 nodes (got {len(raw)})")
    out, seen = [], set()
    for n in raw:
        if not isinstance(n, dict):
            raise BlueprintError("every node is an object")
        nid = str(n.get("id") or "").strip()[:40]
        if not nid or nid in seen:
            raise BlueprintError("every node needs its own id")
        seen.add(nid)
        kind = str(n.get("kind") or "agent").strip().lower()
        if kind not in KINDS:
            raise BlueprintError(f"'{kind}' is not a kind of node (agent or block)")
        try:
            x = max(0.0, min(20000.0, float(n.get("x") or 0)))
            y = max(0.0, min(20000.0, float(n.get("y") or 0)))
        except (TypeError, ValueError):
            x = y = 0.0
        persona = str(n.get("persona") or "").strip()[:NAME_CAP] or None
        block = None
        if kind == "block":
            try:
                block = int(n.get("block"))
            except (TypeError, ValueError):
                raise BlueprintError(f"node '{nid}': a block node points at a saved blueprint by id") from None
        out.append({"id": nid, "kind": kind, "title": str(n.get("title") or "").strip()[:TITLE_CAP],
                    "desc": str(n.get("desc") or "")[:DESC_CAP], "persona": persona, "block": block, "x": x, "y": y})
    return out


def _norm_edges(raw: Any, ids: set[str]) -> list[dict]:
    if raw in (None, ""):
        raw = []
    if not isinstance(raw, list):
        raise BlueprintError("edges are a list of {from, to}")
    if len(raw) > MAX_EDGES:
        raise BlueprintError(f"a blueprint holds at most {MAX_EDGES} wires (got {len(raw)})")
    out, seen = [], set()
    for e in raw:
        if not isinstance(e, dict):
            raise BlueprintError("every wire is an object")
        a, b = str(e.get("from") or "").strip(), str(e.get("to") or "").strip()
        if a not in ids or b not in ids:
            raise BlueprintError("a wire points at a node that is not on the canvas")
        if a == b:
            raise BlueprintError("a node cannot be wired into itself")
        if (a, b) in seen:
            continue
        seen.add((a, b))
        out.append({"from": a, "to": b})
    return out


def order(nodes: list[dict], edges: list[dict]) -> list[str]:
    """The node ids in a working order: every node after the nodes wired into it. A graph that loops back on itself
    has no such order and is refused."""
    indeg = {n["id"]: 0 for n in nodes}
    kids: dict[str, list[str]] = {n["id"]: [] for n in nodes}
    for e in edges:
        indeg[e["to"]] += 1
        kids[e["from"]].append(e["to"])
    ready = [n["id"] for n in nodes if indeg[n["id"]] == 0]   # (input order: stable, predictable)
    out: list[str] = []
    while ready:
        nid = ready.pop(0)
        out.append(nid)
        for k in kids[nid]:
            indeg[k] -= 1
            if indeg[k] == 0:
                ready.append(k)
    if len(out) != len(nodes):
        stuck = sorted(set(indeg) - set(out))
        raise BlueprintError(f"the workflow loops back on itself ({', '.join(stuck)}): a node may not wait on itself")
    return out


# ---------------------------------------------------------------- the store

class Blueprints:
    """The blueprints and their runs, in SQLite (safe across threads and across processes)."""

    def __init__(self, path: Path, cfg: dict | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self._lock = threading.RLock()
        self.db = store.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS blueprints(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, description TEXT
                DEFAULT '', nodes TEXT DEFAULT '[]', edges TEXT DEFAULT '[]', is_block INTEGER DEFAULT 0,
                created REAL, updated REAL);
            CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY AUTOINCREMENT, bp_id INTEGER, request TEXT,
                started REAL, finished REAL, status TEXT, session TEXT DEFAULT '', answer TEXT DEFAULT '',
                error TEXT DEFAULT '', seconds REAL DEFAULT 0, nodes TEXT DEFAULT '[]');
            CREATE INDEX IF NOT EXISTS runs_bp ON runs(bp_id, id);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value INTEGER);
            INSERT OR IGNORE INTO meta VALUES('rev', 0);
        """)
        self.db.commit()

    # -- plumbing ----------------------------------------------------------------------------
    def _run(self, sql: str, args=(), touch: bool = True) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            if touch:
                self.db.execute("UPDATE meta SET value=value+1 WHERE key='rev'")
            self.db.commit()
            return cur

    def _all(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    def rev(self) -> int:
        """Goes up on every change, by any process: a page that holds the last one knows nothing changed."""
        return self._all("SELECT value FROM meta WHERE key='rev'")[0][0]

    def close(self) -> None:
        with self._lock:
            self.db.close()

    # -- blueprints ----------------------------------------------------------------------------
    @staticmethod
    def _bp(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["is_block"] = bool(d["is_block"])
        try:
            d["nodes"] = json.loads(d.get("nodes") or "[]")
        except (TypeError, ValueError):
            d["nodes"] = []
        try:
            d["edges"] = json.loads(d.get("edges") or "[]")
        except (TypeError, ValueError):
            d["edges"] = []
        return d

    def get(self, bid: int) -> dict | None:
        rows = self._all("SELECT * FROM blueprints WHERE id=?", (bid,))
        return self._bp(rows[0]) if rows else None

    def need(self, bid: int) -> dict:
        b = self.get(bid)
        if b is None:
            raise BlueprintError(f"no blueprint {bid}")
        return b

    def blueprints(self) -> list[dict]:
        """Every blueprint, with how its last run went."""
        out = []
        for r in self._all("SELECT * FROM blueprints ORDER BY id"):
            b = self._bp(r)
            last = self._all("SELECT id, status, started, finished, seconds, request FROM runs "
                             "WHERE bp_id=? AND status NOT IN ('running','queued') ORDER BY id DESC LIMIT 1", (b["id"],))
            b["last"] = dict(last[0]) if last else None
            b["running"] = bool(self._all("SELECT 1 FROM runs WHERE bp_id=? AND status IN ('running','queued') LIMIT 1", (b["id"],)))
            out.append(b)
        return out

    def save(self, name: str, nodes: Any, edges: Any = None, description: str = "", is_block: bool = False,
             bid: int | None = None) -> dict:
        """Make or change a blueprint. The graph is checked before anything is written: ids, wires, blocks that
        exist, no loop back on itself (even through blocks)."""
        name = " ".join(str(name or "").split())[:NAME_CAP]
        if not name:
            raise BlueprintError("a blueprint needs a name")
        nodes = _norm_nodes(nodes)
        if len(nodes) > int(self.cfg["max_nodes"]):
            raise BlueprintError(f"a blueprint holds at most {self.cfg['max_nodes']} nodes (blueprint.max_nodes)")
        ids = {n["id"] for n in nodes}
        edges = _norm_edges(edges, ids)
        order(nodes, edges)                       # (refuses a loop; the order is what a run follows)
        for n in nodes:
            if n["kind"] == "block":
                if n["block"] == bid:
                    raise BlueprintError(f"node '{n['id']}' is a block of this very blueprint")
                if self.get(n["block"]) is None:
                    raise BlueprintError(f"node '{n['id']}' points at blueprint {n['block']}, which is not saved")
        if bid is None:
            if len(self._all("SELECT 1 FROM blueprints")) >= int(self.cfg["max_blueprints"]):
                raise BlueprintError(f"that is the last blueprint this workspace keeps ({self.cfg['max_blueprints']})")
        else:
            self.need(bid)
            self._check_no_cycle(bid, nodes)
        description = " ".join(str(description or "").split())[:DESC_CAP]
        now = time.time()
        with self._lock:
            if bid is None:
                cur = self._run("INSERT INTO blueprints(name, description, nodes, edges, is_block, created, updated) "
                                "VALUES(?,?,?,?,?,?,?)",
                                (name, description, json.dumps(nodes), json.dumps(edges), int(is_block), now, now))
                bid = cur.lastrowid
            else:
                self._run("UPDATE blueprints SET name=?, description=?, nodes=?, edges=?, is_block=?, updated=? "
                          "WHERE id=?", (name, description, json.dumps(nodes), json.dumps(edges), int(is_block), now, bid))
        return self.need(bid)

    def _check_no_cycle(self, bid: int, nodes: list[dict]) -> None:
        """A blueprint may not end up waiting on itself through blocks: whatever it points at may not point (in any
        chain) back at it."""
        target = {n["block"] for n in nodes if n["kind"] == "block" and n["block"] is not None}
        stack, seen = list(target), set()
        while stack:
            cur = stack.pop()
            if cur == bid:
                raise BlueprintError("a block cannot end up inside itself: this blueprint is one of the blocks it uses")
            if cur in seen:
                continue
            seen.add(cur)
            other = self.get(cur)
            if other:
                stack += [n["block"] for n in other["nodes"] if n["kind"] == "block" and n["block"] is not None]

    def delete(self, bid: int) -> bool:
        used = [b["id"] for b in self.blueprints()
                if any(n["kind"] == "block" and n["block"] == bid for n in b["nodes"])]
        if used:
            raise BlueprintError(f"blueprint {', '.join(map(str, used))} uses it as a block: unwire those first")
        with self._lock:
            if not self.db.execute("DELETE FROM blueprints WHERE id=?", (bid,)).rowcount:
                return False
            self.db.execute("DELETE FROM runs WHERE bp_id=?", (bid,))
            self.db.execute("UPDATE meta SET value=value+1 WHERE key='rev'")
            self.db.commit()
        return True

    def rename(self, bid: int, name: str, description: str | None = None, is_block: bool | None = None) -> dict:
        b = self.need(bid)
        name = " ".join(str(name or "").split())[:NAME_CAP]
        if not name:
            raise BlueprintError("a blueprint needs a name")
        description = b["description"] if description is None else " ".join(str(description).split())[:DESC_CAP]
        is_block = b["is_block"] if is_block is None else bool(is_block)
        self._run("UPDATE blueprints SET name=?, description=?, is_block=?, updated=? WHERE id=?",
                  (name, description, int(is_block), time.time(), bid))
        return self.need(bid)

    # -- runs ----------------------------------------------------------------------------------
    def add_run(self, bid: int, request: str) -> int:
        self.need(bid)
        return self._run("INSERT INTO runs(bp_id, request, started, status) VALUES(?,?,?,'queued')",
                         (bid, str(request)[:2000], time.time())).lastrowid

    def begin_run(self, rid: int) -> None:
        """The run has a worker: it is now running, not queued."""
        self._run("UPDATE runs SET status='running', started=? WHERE id=? AND status='queued'", (time.time(), rid))

    def finish_run(self, rid: int, status: str, answer: str = "", error: str = "", session: str | None = None,
                   node_log: list | None = None) -> None:
        self._run("UPDATE runs SET finished=?, status=?, answer=?, error=?, session=?, nodes=? WHERE id=?",
                  (time.time(), status, str(answer or "")[:ANSWER_CAP], str(error or "")[:2000], session or "",
                   json.dumps(node_log or [])[:200000], rid))

    def runs(self, bid: int, limit: int = 20) -> list[dict]:
        out = []
        for r in self._all("SELECT * FROM runs WHERE bp_id=? ORDER BY id DESC LIMIT ?", (bid, max(1, min(limit, 100)))):
            d = dict(r)
            try:
                d["nodes"] = json.loads(d.get("nodes") or "[]")
            except (TypeError, ValueError):
                d["nodes"] = []
            out.append(d)
        return out

    def reap(self, now: float | None = None) -> bool:
        """End runs whose process died mid-run (a restart, a crash): nothing beats them any more."""
        now = now or time.time()
        stale = self._all("SELECT id FROM runs WHERE status='running' AND started < ?", (now - 6 * 3600,))
        for r in stale:
            self.finish_run(r["id"], "interrupted", error="the dashboard went away mid-run")
        return bool(stale)

    def trim(self) -> None:
        """Keep the last `keep_runs` runs of each blueprint."""
        keep = int(self.cfg["keep_runs"])
        self._run("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs r2 WHERE r2.bp_id=runs.bp_id "
                  "ORDER BY id DESC LIMIT ?) AND status NOT IN ('running','queued')", (keep,))

    def active(self, bid: int | None = None) -> list[dict]:
        sql = "SELECT * FROM runs WHERE status IN ('running','queued')" + (" AND bp_id=?" if bid is not None else "")
        return [dict(r) for r in self._all(sql, (bid,) if bid is not None else ())]


# ---------------------------------------------------------------- running a blueprint

def _context_cap(cfg: dict) -> int:
    return int(cfg.get("context_cap", DEFAULTS["context_cap"]))


def _node_prompt(request: str, node: dict, upstream: list[tuple[str, str]], cap: int) -> str:
    """What a node is told: the request, its own description, and what the workers wired into it produced."""
    parts = [f"You are one worker in a blueprint team. The request the team is working on:", request.strip()]
    if node["desc"]:
        parts.append(f"Your part in the workflow ({node['title'] or node['kind']}):\n{node['desc'].strip()}")
    ups = [(t, a) for t, a in upstream if a]
    if ups:
        room, shown = cap - sum(len(a) for _, a in ups), []
        for title, answer in ups:                       # newest-last reads better; keep what fits
            answer = answer.strip()[:max(200, room)]
            room -= len(answer)
            shown.append(f"[{title}]\n{answer}")
        parts.append("What the workers wired into you produced:\n\n" + "\n\n".join(shown))
    if not node["desc"] and not ups:
        parts.append("No special part was described for you: do what the request needs, as this assistant.")
    return "\n\n".join(parts)


def run_blueprint(bp: dict, request: str, get: Callable[[int], dict | None],
                  make_harness: Callable[[Callable[[str, dict], None]], Any] | None = None,
                  cancel: threading.Event | None = None, timeout: float = 3600.0,
                  on_step: Callable[[dict], None] | None = None, cfg: dict | None = None, depth: int = 0,
                  harness: Any = None) -> dict:
    """Do one blueprint: -> {status, answer, error, session, nodes}. `get(bid)` looks a block up; `make_harness(on_event)`
    builds the harness (one fresh session for the whole team) - or `harness` is one already running, which is how a block
    node keeps the team's session; `on_step(step)` is called after each node, so a page can watch the team work.
    Never raises."""
    cfg = {**DEFAULTS, **(cfg or {})}
    cancel = cancel if cancel is not None else threading.Event()
    holder: dict[str, Any] = {}
    owns = False
    timed_out = threading.Event()

    def on_event(kind: str, data: dict) -> None:
        if kind == "question" and holder.get("h") is not None:   # nobody to ask: carry on
            try:
                holder["h"].answer(data["question"]["id"],
                                   data["question"]["options"][0] if data["question"].get("kind") == "location" else NOBODY)
            except Exception:  # noqa: BLE001
                pass
    t_start = time.time()
    try:
        h = holder["h"] = harness if harness is not None else make_harness(on_event)
        owns = harness is None
        timed_out_e = timed_out

        def stop(why: threading.Event | None = None) -> None:
            if why is not None:
                why.set()
            h.cancel()
        timer = threading.Timer(timeout, stop, (timed_out_e,))
        timer.daemon = True
        timer.start()
        done = threading.Event()

        def watch() -> None:   # the Stop button
            while not done.is_set():
                if cancel.wait(0.5):
                    h.cancel()
                    return
        threading.Thread(target=watch, name="blueprint-stop", daemon=True).start()
        try:
            out = _run_graph(bp, request, get, h, cancel, cfg, on_step, depth, timed_out, t_start)
        finally:
            timer.cancel()
            done.set()
        out["session"] = h.session
        return out
    except Exception as e:  # noqa: BLE001 - a broken blueprint is an error result, not a dead server
        return {"status": "error", "answer": "", "error": f"{type(e).__name__}: {e}", "session": "", "nodes": []}
    finally:
        # the team's harness goes out of scope as the run ends: close it (only the one that made it), or the MCP
        # servers it started stay running, one set per run ever made
        if owns:
            job_h = holder.get("h")
            if job_h is not None:
                try:
                    job_h.close()
                except Exception:  # noqa: BLE001
                    pass


def _run_graph(bp: dict, request: str, get: Callable[[int], dict | None], h, cancel: threading.Event,
               cfg: dict, on_step: Callable[[dict], None] | None, depth: int, timed_out: threading.Event,
               t_start: float) -> dict:
    """The nodes of one blueprint, in working order, each a turn of the same session. A block node runs the blueprint
    it points at in the same session and hands its answer on like any other node."""
    nodes = {n["id"]: n for n in bp["nodes"]}
    seq = order(bp["nodes"], bp["edges"])
    incoming: dict[str, list[str]] = {nid: [] for nid in seq}
    for e in bp["edges"]:
        incoming[e["to"]].append(e["from"])
    answers: dict[str, str] = {}
    log: list[dict] = []
    status, error = "ok", ""
    for nid in seq:
        if cancel.is_set() or timed_out.is_set():
            for rest in seq[seq.index(nid):]:
                step = {"id": rest, "title": nodes[rest]["title"] or nodes[rest]["persona"] or nodes[rest]["kind"],
                        "status": "cancelled", "answer": "", "error": "", "seconds": 0.0}
                log.append(step)
                if on_step:
                    on_step(step)
            status = "cancelled" if cancel.is_set() else "error"
            error = error or ("stopped" if cancel.is_set() else f"stopped after {int(cfg['timeout_minutes'])} minutes")
            break
        node = nodes[nid]
        step = {"id": nid, "title": node["title"] or node["persona"] or node["kind"], "status": "running",
                "answer": "", "error": "", "seconds": 0.0}
        log.append(step)
        if on_step:
            on_step(step)
        t0 = time.time()
        try:
            if node["kind"] == "block":
                other = get(node["block"]) if depth < 4 else None
                if other is None:
                    raise BlueprintError(f"block node '{nid}' points at a blueprint that is not there")
                sub = run_blueprint(other, request, get, cancel=cancel, timeout=timeout_left(cfg, t_start),
                                    cfg=cfg, depth=depth + 1, harness=h)   # (a block keeps the team's session)
                step["status"] = sub["status"]
                step["answer"] = sub["answer"]
                step["error"] = sub["error"]
                step["nodes"] = sub.get("nodes", [])
            else:
                prompt = _node_prompt(request, node, [(nodes[u]["title"] or nodes[u]["persona"] or u, answers.get(u, ""))
                                                      for u in incoming[nid]], _context_cap(cfg))
                r = h.turn(prompt, force=node["persona"] or None)
                lead = r.tasks[0] if r.tasks else None
                step["answer"] = r.answer or ""
                if timed_out.is_set():
                    step["status"] = "error"
                    step["error"] = f"stopped after {int(cfg['timeout_minutes'])} minutes (blueprint.timeout_minutes)"
                elif r.cancelled or cancel.is_set():
                    step["status"] = "cancelled"
                elif lead is not None and lead.status in ("failed", "rejected"):
                    step["status"] = "error"
                    step["error"] = "the assistant could not do it"
                else:
                    step["status"] = "ok"
        except Exception as e:  # noqa: BLE001 - one broken node stops the team, and says why
            step["status"] = "error"
            step["error"] = f"{type(e).__name__}: {e}"
        step["seconds"] = round(time.time() - t0, 1)
        answers[nid] = step["answer"]
        if on_step:
            on_step(step)
        if step["status"] != "ok":
            status, error = ("cancelled", step["error"] or "stopped") if step["status"] == "cancelled" \
                else ("error", step["error"] or "a node failed")
            break
    outs = [nid for nid in seq if not any(e["from"] == nid for e in bp["edges"])] or seq[-1:]
    answer = "\n\n".join(f"[{nodes[nid]['title'] or nodes[nid]['persona'] or nid}]\n{answers[nid]}"
                           for nid in outs if answers.get(nid))
    return {"status": status if status != "ok" or log else "error", "answer": answer, "error": error,
            "session": "", "nodes": log}


def timeout_left(cfg: dict, t0: float) -> float:
    return max(60.0, float(cfg["timeout_minutes"]) * 60 - (time.time() - t0))


# ---------------------------------------------------------------- running one at a time

class Runner:
    """Runs blueprints one at a time on a thread of its own (local models serve one team well, not several).
    `execute(bp, request, cancel, on_step) -> {status, answer, error, session, nodes}` does a run (the dashboard gives
    `_run_blueprint`); `on_change()` fires when a run starts or ends so pages refresh."""

    def __init__(self, bps: Blueprints, execute: Callable[..., dict], on_change: Callable[[], None] | None = None,
                 on_done: Callable[[dict, dict], None] | None = None):
        self.bps, self.execute, self.on_change, self.on_done = bps, execute, on_change, on_done
        self._q: queue.Queue = queue.Queue()
        self._mine: dict[int, tuple[int, threading.Event]] = {}   # bp id -> (run id, its Stop)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="blueprint-queue", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            for _, ev in list(self._mine.values()):
                ev.set()
            t = self._thread
            self._thread = None
        if t is not None:
            t.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                bid, rid = self._q.get(timeout=1.0)
            except queue.Empty:
                continue
            self._worker = threading.Thread(target=self._do, args=(bid, rid), name=f"blueprint-{bid}", daemon=True)
            self._worker.start()
            self._worker.join()          # one team at a time: the next waits for this one
            self._worker = None

    def _do(self, bid: int, rid: int) -> None:
        ev = threading.Event()
        with self._lock:
            if self._stop.is_set():
                return
            self._mine[bid] = (rid, ev)
        bp = self.bps.get(bid)
        run = next((r for r in self.bps.active(bid) if r["id"] == rid), None)
        try:
            if bp is None or run is None:
                if bp is None:
                    self.bps.finish_run(rid, "interrupted", error="the blueprint was deleted before the run started")
                return
            self.bps.begin_run(rid)
            out = self.execute(bp, run["request"], ev)
        except Exception as e:  # noqa: BLE001
            out = {"status": "error", "answer": "", "error": f"{type(e).__name__}: {e}", "session": "", "nodes": []}
        finally:
            with self._lock:
                self._mine.pop(bid, None)
        self.bps.finish_run(rid, out["status"], out.get("answer", ""), out.get("error", ""),
                            out.get("session") or None, out.get("nodes") or [])
        self.bps.trim()
        if self.on_change:
            self.on_change()
        if self.on_done and bp:
            self.on_done(bp, {**run, **out})

    def run_now(self, bid: int, request: str) -> dict:
        """Queue a blueprint to run with this request. Runs go one at a time: a second ask queues behind the first."""
        bp = self.bps.need(bid)
        rid = self.bps.add_run(bid, request)
        self._q.put((bid, rid))
        self.start()
        if self.on_change:
            self.on_change()
        return {"id": rid, "bp": bp["id"], "name": bp["name"], "request": request, "status": "queued"}

    def stop_run(self, bid: int) -> bool:
        with self._lock:
            mine = self._mine.get(bid)
        if mine is None:
            return False
        mine[1].set()
        return True

    def running(self) -> bool:
        with self._lock:
            return bool(self._mine) or bool(self.bps.active())


# ---------------------------------------------------------------- the command line

def _line(b: dict) -> str:
    kind = "block" if b["is_block"] else "team"
    last = b.get("last")
    return (f"{b['id']:>3}  {b['name']:<28} {kind:<6} {len(b['nodes'])} nodes, {len(b['edges'])} wires  "
            + (f"last: {last['status']} {ago(last['finished'])}" if last else "never run"))


def _show(b: dict) -> str:
    out = [f"blueprint {b['id']}: {b['name']}" + (" (block)" if b["is_block"] else ""), b["description"]]
    for n in b["nodes"]:
        who = n["persona"] or ("Jev routes" if n["kind"] == "agent" else f"block #{n['block']}")
        out.append(f"  [{n['id']}] {n['kind']}: {n['title'] or who} ({who})" + (f" - {n['desc'][:80]}" if n["desc"] else ""))
    for e in b["edges"]:
        out.append(f"  {e['from']} -> {e['to']}")
    return "\n".join(x for x in out if x)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="paragon blueprint",
                                 description="Workflows of assistants drawn as a node graph (docs/architecture/26-blueprint.md)")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list", help="the blueprints (the default)")
    show = sub.add_parser("show", help="a blueprint's nodes and wires")
    show.add_argument("id", type=int)
    run = sub.add_parser("run", help="run a blueprint now, here, and print the answer")
    run.add_argument("id", type=int)
    run.add_argument("request", help="what the team should do")
    runs = sub.add_parser("runs", help="what a blueprint's runs did")
    runs.add_argument("id", type=int)
    rm = sub.add_parser("rm", help="remove a blueprint and its runs")
    rm.add_argument("id", type=int)
    block = sub.add_parser("block", help="mark a blueprint as a reusable block (or not)")
    block.add_argument("id", type=int)
    block.add_argument("--off", action="store_true", help="stop being a block")
    args = ap.parse_args(argv)
    from .config import load_config
    cfg = load_config()
    bps = Blueprints(cfg.workspace / "blueprint.db", settings(cfg.raw))
    try:
        if args.cmd in (None, "list"):
            rows = bps.blueprints()
            print("\n".join(_line(b) for b in rows) if rows else "no blueprints yet (the dashboard's Blueprint page draws one)")
        elif args.cmd == "show":
            print(_show(bps.need(args.id)))
        elif args.cmd == "rm":
            print("removed" if bps.delete(args.id) else f"no blueprint {args.id}")
        elif args.cmd == "block":
            b = bps.rename(args.id, bps.need(args.id)["name"], is_block=not args.off)
            print(f"blueprint {b['id']}: {'is a block now' if b['is_block'] else 'no longer a block'}")
        elif args.cmd == "runs":
            bps.need(args.id)
            for r in bps.runs(args.id):
                when = datetime.fromtimestamp(r["started"] or 0)
                print(f"{r['id']:>4}  {when:%a %d %b %H:%M}  {r['status']:<11} {r['seconds']:>6.0f}s  {r['session']}  "
                      f"{(r['error'] or r['answer'] or '')[:80]!r}")
        elif args.cmd == "run":
            from .orchestrator import Harness
            bp = bps.need(args.id)
            cancel = threading.Event()
            rid = bps.add_run(bp["id"], args.request)
            out = run_blueprint(bp, args.request, bps.get, lambda oe: Harness(cfg, on_event=oe), cancel,
                                float(bps.cfg["timeout_minutes"]) * 60, cfg=bps.cfg)
            bps.finish_run(rid, out["status"], out["answer"], out["error"], out["session"] or None, out["nodes"])
            for s in out["nodes"]:
                print(f"  [{s['status']:<9}] {s['title']}: {(s['error'] or s['answer'])[:100]!r}")
            print(out["answer"] or out["error"])
            return 0 if out["status"] == "ok" else 1
    except BlueprintError as e:
        print(f"paragon blueprint: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
