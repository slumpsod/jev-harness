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
A wire that goes back is refused at save time; repeating the work is an option of its own (`loop`, `_Run.looped`). Runs go one at a time; the page can stop one.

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

from . import standing, store
from .team_board import Board

DEFAULTS = {"max_steps": None, "timeout_minutes": 60, "keep_runs": 30, "max_blueprints": 60, "max_nodes": 30, "answer_cap": 6000,
            "context_cap": 8000, "check": True, "check_retries": 1, "check_persona": None, "accept": False,
            "on_fail": "skip", "parallel": 1, "board": True, "lead_persona": None, "lead_rounds": 3}
NAME_CAP, DESC_CAP, TITLE_CAP = 80, 4000, 80
MAX_EDGES = 120
MAX_PASSES = 10             # of a loop, the first one included
PASS_MIN = 120             # seconds each step of one more pass must have left, or it is not begun
BEAT_SECONDS, STALE_SECONDS = 30, 180   # a live run is beaten every 30 s; one not beaten for 3 minutes is dead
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

# an agent node may pin what its turns run on: {provider, model} required, the rest optional and
# filled from the persona when left out (docs/architecture/26-blueprint.md, "Running a team")
MODEL_KEYS = ("think", "effort", "thinking", "temperature", "max_tokens", "context_length", "native_tools")


def _norm_model(raw: Any, nid: str) -> dict:
    """A node's `model` block: provider and model required non-empty strings; think, effort, thinking,
    temperature, max_tokens, context_length, native_tools, extra (an object) and fallback (the same
    shape, without a fallback of its own) optional. Unknown keys are dropped, the way every _norm_*
    here drops them. -> the normalised block."""
    def block(m: dict, where: str, allow_fallback: bool) -> dict:
        if not isinstance(m, dict):
            raise BlueprintError(f"node '{nid}': {where} is an object ({{provider: ..., model: ...}})")
        out: dict[str, Any] = {}
        for key in ("provider", "model"):
            v = m.get(key)
            if not isinstance(v, str) or not v.strip():
                raise BlueprintError(f"node '{nid}': {where} needs a non-empty '{key}' string")
            out[key] = v.strip()
        for key in MODEL_KEYS:
            if m.get(key) is not None:
                out[key] = m[key]
        if m.get("extra") is not None:
            if not isinstance(m["extra"], dict):
                raise BlueprintError(f"node '{nid}': {where}'s extra is an object")
            out["extra"] = m["extra"]
        if allow_fallback and m.get("fallback") is not None:
            out["fallback"] = block(m["fallback"], f"{where}'s fallback", False)
        return out
    if not isinstance(raw, dict):
        raise BlueprintError(f"node '{nid}': a model is an object ({{provider: ..., model: ...}})")
    if not raw:
        raise BlueprintError(f"node '{nid}': a model needs a provider and a model")
    return block(raw, "a model", True)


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
        if nid.startswith("__"):
            raise BlueprintError(f"'{nid}': a node id may not start with '__' (those are the run's own steps)")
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
        model = None
        if n.get("model") is not None:
            if kind != "agent":
                raise BlueprintError(f"node '{nid}': only an assistant can pin a model (a block cannot)")
            model = _norm_model(n["model"], nid)
        node = {"id": nid, "kind": kind, "title": str(n.get("title") or "").strip()[:TITLE_CAP],
                "desc": str(n.get("desc") or "")[:DESC_CAP], "persona": persona, "block": block,
                "model": model, "x": x, "y": y}
        try:   # how much of the team's time this worker gets against the others (an owner who builds the whole program: 3)
            w = float(n.get("weight") or 1)
        except (TypeError, ValueError):
            w = 1.0
        if w != 1:
            node["weight"] = max(0.25, min(8.0, w))
        if n.get("lead"):
            if kind != "agent":
                raise BlueprintError(f"node '{nid}': only an assistant can lead (a block cannot)")
            node["lead"] = True
        out.append(node)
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


MODES, ON_FAIL = ("pipeline", "lead"), ("skip", "stop")


def _norm_options(raw: Any) -> dict:
    """A blueprint's own Run options; a key left out (or None) means the setting in config.yaml `blueprint:`.
    mode: pipeline (the drawn order) | lead (a lead turn plans and gives briefs); on_fail: skip (only what is downstream
    of a failed node is skipped) | stop; parallel: 1 to MAX_PARALLEL (ready branches side by side; the page offers 1, 2, 4, 8); board: true | false (those at work
    at the same time tell each other what they settle: jevh/team_board.py); check: true | false; accept: true | false (workers are told
    up front what the check will look at and check their own part before they finish);
    lead_persona: the assistant that leads; lead_rounds: 1-6; loop: {from, to, passes} (`_norm_loop`)."""
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise BlueprintError("options is an object")
    out: dict[str, Any] = {}
    if raw.get("mode") not in (None, ""):
        m = str(raw["mode"]).strip().lower()
        if m not in MODES:
            raise BlueprintError(f"'{m}' is not a mode (pipeline or lead)")
        out["mode"] = m
    if raw.get("on_fail") not in (None, ""):
        f = str(raw["on_fail"]).strip().lower()
        if f not in ON_FAIL:
            raise BlueprintError(f"'{f}' is not what a failed node does (skip or stop)")
        out["on_fail"] = f
    if raw.get("parallel") not in (None, ""):
        try:
            out["parallel"] = max(1, min(MAX_PARALLEL, int(raw["parallel"])))
        except (TypeError, ValueError):
            raise BlueprintError(f"parallel is a number from 1 to {MAX_PARALLEL}") from None
    if raw.get("check") is not None:
        out["check"] = bool(raw["check"])
    if raw.get("board") is not None:
        out["board"] = bool(raw["board"])
    if raw.get("accept") is not None:
        out["accept"] = bool(raw["accept"])
    if raw.get("check_mode") not in (None, ""):
        cm = str(raw["check_mode"]).strip().lower()
        if cm not in CHECK_MODES:
            raise BlueprintError(f"'{cm}' is not a check mode (run or read)")
        out["check_mode"] = cm
    if raw.get("lead_persona"):
        out["lead_persona"] = str(raw["lead_persona"]).strip()[:NAME_CAP]
    if raw.get("lead_rounds") not in (None, ""):
        try:
            out["lead_rounds"] = max(1, min(6, int(raw["lead_rounds"])))
        except (TypeError, ValueError):
            raise BlueprintError("lead_rounds is a number from 1 to 6") from None
    if raw.get("loop"):
        out["loop"] = raw["loop"]                 # (checked against the drawing in save: _norm_loop)
    return out


def _norm_loop(raw: Any, nodes: list[dict], edges: list[dict]) -> dict:
    """A loop: when node `from` (the one that reviews) is done, the work goes back to node `to`, which comes before it, and
    everything between them works again on the review, up to `passes` times in all (2 to MAX_PASSES). By id or title."""
    if not isinstance(raw, dict):
        raise BlueprintError("a loop is an object: {from: the one that reviews, to: where the next pass starts, passes: 3}")
    ends = {}
    for k, what in (("from", "which one reviews"), ("to", "where the next pass starts")):
        want = str(raw.get(k) or "").strip()
        hit = [n["id"] for n in nodes if n["id"] == want] or [n["id"] for n in nodes if _title(n).lower() == want.lower()]
        if not hit:
            raise BlueprintError(f"the loop needs to say {what} ('{k}')" + (f": '{want}' is not on the canvas" if want else ""))
        ends[k] = hit[0]
    name = {n["id"]: _title(n) for n in nodes}
    if ends["from"] == ends["to"] or ends["from"] not in _below(ends["to"], edges):
        raise BlueprintError(f"the loop goes back: '{name[ends['to']]}' must work somewhere before '{name[ends['from']]}'")
    for m, lid in ((e["from"], e["to"]) for e in edges if any(n["id"] == e["to"] and n.get("lead") for n in nodes)):
        if m in ends.values():
            raise BlueprintError(f"'{name[m]}' is on {name[lid]}'s team: loop from or to {name[lid]} instead")
    try:
        passes = int(raw.get("passes") or 3)
    except (TypeError, ValueError):
        raise BlueprintError(f"passes is a number from 2 to {MAX_PASSES}") from None
    return {**ends, "passes": max(2, min(MAX_PASSES, passes))}


def teams(nodes: list[dict], edges: list[dict]) -> dict[str, list[str]]:
    """{lead node id: the ids of the nodes wired into it}: a node marked `lead` leads the nodes wired into it - it gives
    them briefs and judges what they make - instead of them running on their own. Refused: a lead with nobody wired
    into it, and a node on two leads' teams."""
    leads = [n["id"] for n in nodes if n.get("lead")]
    name = {n["id"]: n.get("title") or n.get("persona") or n["id"] for n in nodes}   # (said by title, as on the page)
    out: dict[str, list[str]] = {}
    on: dict[str, str] = {}
    for lid in leads:
        team = [e["from"] for e in edges if e["to"] == lid]
        if not team:
            raise BlueprintError(f"'{name[lid]}' leads, but nothing is wired into it: wire its team into it")
        for m in team:
            if m in on:
                raise BlueprintError(f"'{name[m]}' is wired into two leads ({name[on[m]]} and {name[lid]}): a worker is on "
                                     "one lead's team")
            on[m] = lid
        out[lid] = team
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
        stuck = [n.get("title") or n.get("persona") or n["id"] for n in nodes if n["id"] not in out]
        raise BlueprintError(f"the workflow loops back on itself ({', '.join(stuck)}): a node may not wait on itself")
    return out


def _cap_log(log: list, cap: int, depth: int = 0) -> list:
    """A run's node log with every answer cut at `cap` (a block's sub-log too), so the stored JSON stays whole: cutting
    the JSON text itself would leave it unreadable, and the run would show no nodes at all."""
    out = []
    for s in log[:200]:
        s = dict(s)
        s["answer"] = str(s.get("answer") or "")[:cap]
        s["error"] = str(s.get("error") or "")[:2000]
        if s.get("nodes") and depth < 5:
            s["nodes"] = _cap_log(s["nodes"], cap, depth + 1)
        out.append(s)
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
        if "beat" not in {r[1] for r in self.db.execute("PRAGMA table_info(runs)")}:
            self.db.execute("ALTER TABLE runs ADD COLUMN beat REAL")   # (a store made before runs had a heartbeat)
        if "board" not in {r[1] for r in self.db.execute("PRAGMA table_info(runs)")}:
            self.db.execute("ALTER TABLE runs ADD COLUMN board TEXT DEFAULT '[]'")   # (made before the team board)
        if "options" not in {r[1] for r in self.db.execute("PRAGMA table_info(blueprints)")}:
            self.db.execute("ALTER TABLE blueprints ADD COLUMN options TEXT DEFAULT '{}'")   # (made before Run options)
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
        try:
            d["options"] = _norm_options(json.loads(d.get("options") or "{}"))
        except (TypeError, ValueError, BlueprintError):
            d["options"] = {}
        return d

    def get(self, bid: int) -> dict | None:
        rows = self._all("SELECT * FROM blueprints WHERE id=?", (bid,))
        return self._bp(rows[0]) if rows else None

    def need(self, bid: int) -> dict:
        b = self.get(bid)
        if b is None:
            have = ", ".join(f"{x['id']} {x['name']}" for x in self.blueprints()[:20])
            raise BlueprintError(f"no blueprint {bid}" + (f"; saved: {have}" if have else " (none saved yet)"))
        return b

    def blueprints(self) -> list[dict]:
        """Every blueprint, with how its last run went."""
        out = []
        for r in self._all("SELECT * FROM blueprints ORDER BY id"):
            b = self._bp(r)
            last = self._all("SELECT id, status, started, finished, seconds, request FROM runs "
                             "WHERE bp_id=? AND status NOT IN ('running','queued') ORDER BY id DESC LIMIT 1", (b["id"],))
            b["last"] = dict(last[0]) if last else None
            now = self._all("SELECT id, status, started, request FROM runs WHERE bp_id=? AND status IN "
                            "('running','queued') ORDER BY status DESC, id LIMIT 1", (b["id"],))   # (running before queued)
            b["active"] = dict(now[0]) if now else None
            b["running"] = bool(now)
            out.append(b)
        return out

    def save(self, name: str, nodes: Any, edges: Any = None, description: str = "", is_block: bool = False,
             bid: int | None = None, options: dict | None = None) -> dict:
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
        teams(nodes, edges)                       # (refuses a lead with no team, a worker on two teams)
        if (options or {}).get("mode") == "lead" and any(n.get("lead") for n in nodes):
            raise BlueprintError("a blueprint in lead mode already has one lead over everyone: unmark the lead nodes, "
                                 "or use the drawn order (pipeline) with them")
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
        if options is None:                       # (not given: an edit keeps what the blueprint had)
            options = (self.get(bid) or {}).get("options", {}) if bid is not None else {}
            if options.get("loop"):               # (and an edit that takes one end of its loop away ends the loop)
                try:
                    _norm_loop(options["loop"], nodes, edges)
                except BlueprintError:
                    options = {k: v for k, v in options.items() if k != "loop"}
        options = _norm_options(options)
        if options.get("loop"):
            options["loop"] = _norm_loop(options["loop"], nodes, edges)
        opts = json.dumps(options)
        now = time.time()
        with self._lock:
            if bid is None:
                cur = self._run("INSERT INTO blueprints(name, description, nodes, edges, is_block, created, updated, "
                                "options) VALUES(?,?,?,?,?,?,?,?)",
                                (name, description, json.dumps(nodes), json.dumps(edges), int(is_block), now, now, opts))
                bid = cur.lastrowid
            else:
                self._run("UPDATE blueprints SET name=?, description=?, nodes=?, edges=?, is_block=?, updated=?, "
                          "options=? WHERE id=?",
                          (name, description, json.dumps(nodes), json.dumps(edges), int(is_block), now, opts, bid))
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
        now = time.time()
        return self._run("INSERT INTO runs(bp_id, request, started, status, beat) VALUES(?,?,?,'queued',?)",
                         (bid, str(request)[:2000], now, now)).lastrowid

    def begin_run(self, rid: int) -> None:
        """The run has a worker: it is now running, not queued."""
        now = time.time()
        self._run("UPDATE runs SET status='running', started=?, beat=? WHERE id=? AND status='queued'", (now, now, rid))

    def beat(self, rids, now: float | None = None) -> None:
        """Mark these runs alive (the process doing them is): `reap` ends the ones nothing beats any more."""
        rids = [int(r) for r in rids]
        if rids:
            now = now or time.time()
            with self._lock:
                self.db.executemany("UPDATE runs SET beat=? WHERE id=?", [(now, r) for r in rids])
                self.db.commit()

    def finish_run(self, rid: int, status: str, answer: str = "", error: str = "", session: str | None = None,
                   node_log: list | None = None, board: list | None = None) -> None:
        now = time.time()
        row = self._all("SELECT started FROM runs WHERE id=?", (rid,))
        started = (row[0]["started"] if row else None) or now
        cap = int(self.cfg["answer_cap"])
        self._run("UPDATE runs SET finished=?, seconds=?, status=?, answer=?, error=?, session=?, nodes=?, board=? WHERE id=?",
                  (now, round(max(0.0, now - started), 1), status, str(answer or "")[:cap], str(error or "")[:2000],
                   session or "", json.dumps(_cap_log(node_log or [], cap)), json.dumps(board or []), rid))

    def runs(self, bid: int, limit: int = 20) -> list[dict]:
        out = []
        for r in self._all("SELECT * FROM runs WHERE bp_id=? ORDER BY id DESC LIMIT ?", (bid, max(1, min(limit, 100)))):
            d = dict(r)
            try:
                d["nodes"] = json.loads(d.get("nodes") or "[]")
            except (TypeError, ValueError):
                d["nodes"] = []
            try:
                d["board"] = json.loads(d.get("board") or "[]")
            except (TypeError, ValueError):
                d["board"] = []
            out.append(d)
        return out

    def reap(self, now: float | None = None) -> bool:
        """End runs whose process died (a restart, a crash) while they ran or waited in its queue: nothing beats them
        any more. (Every process doing runs beats them: Runner._heart, the command line's run.)"""
        now = now or time.time()
        stale = self._all("SELECT id FROM runs WHERE status IN ('running','queued') AND "
                          "COALESCE(beat, started, 0) < ?", (now - STALE_SECONDS,))
        for r in stale:
            self.finish_run(r["id"], "interrupted", error="the dashboard went away before the run finished")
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


TEAM_NOTES = "TEAM.md"
CHECK_ID, LEAD_ID = "__check__", "__lead__"
MAX_PARALLEL = 8                # workers side by side at most. More than the model server has slots is allowed: the rest
#                                 wait for a free slot (llm.OpenAICompat keeps waiting while every slot is busy)
LEAD_ASSIGN = 4                 # briefs a lead may give out in one round; more when `parallel` is higher
CHECK_MODES = ("run", "read")   # the check runs the work and cites what it saw | reads it (the first version)


def _team_rules(team_dir: Path | None) -> str:
    """The team's working agreement (docs/architecture/26-blueprint.md, "Working as a team"): one shared folder as the
    source of truth, a notes file every worker reads first and adds to, and a way to say it was blocked instead of
    guessing in silence. Workers that make hidden decisions apart (a style, a name, a path) is the commonest way a
    team's parts fail to fit."""
    lines = []
    if team_dir is not None:
        lines.append(f"Your team shares one folder: {team_dir}\n"
                     f"- Put every file you make for the team there (not in a folder of your own), and give paths in "
                     f"your answer.\n"
                     f"- First read {team_dir / TEAM_NOTES} if it is there: the decisions the workers before you made "
                     f"(style, names, file paths, assumptions). Stay consistent with them.\n"
                     f"- Before you finish, add a few lines to it: what you made (with paths) and any decision the "
                     f"workers after you must follow.\n"
                     f"- If the folder has SPEC.md or INTERFACES.md, it is the team's contract: use its names, files, "
                     f"functions and formats exactly, and do not change it (unless writing it is your part). If it is "
                     f"wrong or lacks what you need, do your best within it and say so with BLOCKED (below).")
    lines.append("If you cannot do your part as described, do what you can, then start your answer with 'BLOCKED:' and "
                 "say what was missing and what you assumed instead. Do not ask anyone: nobody is here to answer.")
    return "\n".join(lines) + standing.block()


# What "done" means, told to a worker before it starts (the same things _check_prompt gives the checker): the request's
# own requirements were learned only when the check failed a part, one redo later.
ACCEPTANCE = ("What done means: when the team has finished, its work is checked against the request: every requirement "
              "in it (exact numbers, names, formats, file names, what must be included or left out), each worker's part, "
              "and that the files really exist. Before you finish, list the requirements that apply to your part, check "
              "each one against what you actually made (open the file, count, run it: not from memory), fix what fails, "
              "and say in your answer which you checked.")
REVIEWS = "REVIEWS.md"    # in the team folder: the review of every pass of a loop
LOOP_ASK = ("{who} whether the team works another pass on it. List what should be fixed, the most important first: where it is, "
            "what is wrong and what to do about it. Look at the work itself, not only at what the workers said. {last}Then "
            "end your answer with one line that is exactly `VERDICT: PASS` when the request is met and nothing left is worth "
            "another pass, or `VERDICT: AGAIN` when something is.")
MAX_FILES_LISTED = 30     # files named per upstream worker in a prompt (the rest are counted)


def _snapshot(team_dir: Path | None) -> dict[str, tuple[int, int]]:
    """The team folder's files now: {path relative to it: (size, modified time)}. TEAM.md is the team's notes, not work."""
    if team_dir is None:
        return {}
    out: dict[str, tuple[int, int]] = {}
    try:
        for p in team_dir.rglob("*"):
            if p.is_file() and p.name not in (TEAM_NOTES, REVIEWS):
                st = p.stat()
                out[p.relative_to(team_dir).as_posix()] = (st.st_size, st.st_mtime_ns)
    except OSError:
        pass
    return out


def _made(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[tuple[str, int, str]]:
    """What a worker made or changed in the team folder: [(path, size, 'new' | 'changed')], by path."""
    return [(p, v[0], "changed" if p in before else "new") for p, v in sorted(after.items()) if before.get(p) != v]


def _file_lines(files: list[tuple[str, int, str]]) -> str:
    def size(n: int) -> str:
        return f"{n} bytes" if n < 10240 else f"{n / 1024:.0f} KB" if n < 10 * 1048576 else f"{n / 1048576:.0f} MB"
    lines = [f"  {p} ({size(n)}, {how})" for p, n, how in files[:MAX_FILES_LISTED]]
    if len(files) > MAX_FILES_LISTED:
        lines.append(f"  ... and {len(files) - MAX_FILES_LISTED} more")
    return "\n".join(lines)


def _node_prompt(request: str, node: dict, upstream: list[tuple[str, str]], cap: int, team_dir: Path | None = None,
                 feedback: str = "", earlier: str = "",
                 upstream_files: list[tuple[str, list[tuple[str, int, str]]]] | None = None,
                 accept: bool = False, note: str = "") -> str:
    """What a node is told: the request, its own description, what the workers wired into it produced, and how the
    team works together. On a re-run after a check, also what the check found and what it answered before."""
    parts = [f"You are one worker in a blueprint team. The request the team is working on:", request.strip()]
    if node["desc"]:
        parts.append(f"Your part in the workflow ({node['title'] or node['kind']}):\n{node['desc'].strip()}")
    ups = [(t, a.strip()) for t, a in upstream if a and a.strip()]
    if ups:
        parts.append("What the workers wired into you produced:\n\n"
                     + "\n\n".join(f"[{t}]\n{a}" for t, a in _share(ups, cap)))
    made = [(t, f) for t, f in (upstream_files or []) if f]
    if made and team_dir is not None:
        parts.append(f"Files the workers wired into you made or changed in the team folder ({team_dir}); open the ones "
                     "your part needs first:\n" + "\n".join(f"[{t}]\n{_file_lines(f)}" for t, f in made))
    if not node["desc"] and not ups:
        parts.append("No special part was described for you: do what the request needs, as this assistant.")
    if feedback:
        parts.append("A check of the team's work found a problem with your part. Redo it, fixing this:\n"
                     + feedback.strip()[:3000]
                     + (f"\n\nYour answer last time, for reference:\n{earlier.strip()[:3000]}" if earlier.strip() else ""))
    if note:
        parts.append(note)
    if accept:
        parts.append(ACCEPTANCE)
    parts.append(_team_rules(team_dir))
    return "\n\n".join(parts)


def _share(ups: list[tuple[str, str]], cap: int) -> list[tuple[str, str]]:
    """Fit the upstream answers into `cap` characters between them: short ones whole, the room left split evenly
    among the long ones, and a cut one says so (the worker must not take a cut answer for the whole)."""
    cap = max(400, int(cap))
    if sum(len(a) for _, a in ups) <= cap:
        return ups
    sizes = {i: len(a) for i, (_, a) in enumerate(ups)}
    room, left = cap, sorted(sizes, key=sizes.get)
    give: dict[int, int] = {}
    while left:
        each = room // len(left)
        i = left[0]
        if sizes[i] <= each:            # fits in an even share: whole, and the rest share what it left
            give[i] = sizes[i]
            room -= sizes[i]
            left.pop(0)
        else:                           # every one left is longer than its share: cut them all to it
            for j in left:
                give[j] = each
            break
    out = []
    for i, (t, a) in enumerate(ups):
        if give[i] < len(a):
            a = a[:give[i]].rstrip() + f"\n[... cut here: {len(a) - give[i]} more characters not shown]"
        out.append((t, a))
    return out


def options(bp: dict, cfg: dict) -> dict:
    """How this blueprint runs: the settings' defaults (config.yaml `blueprint:`), with the blueprint's own options on
    top (the page's Run options; `Blueprints.save(options=...)`)."""
    own = bp.get("options") or {}
    out = {"mode": "pipeline", "on_fail": cfg.get("on_fail", "skip"), "parallel": int(cfg.get("parallel", 1)),
           "board": bool(cfg.get("board", True)),
           "check": bool(cfg.get("check", True)), "accept": bool(cfg.get("accept", False)),
           "check_mode": cfg.get("check_mode") or "run",
           "lead_persona": cfg.get("lead_persona") or None,
           "lead_rounds": int(cfg.get("lead_rounds", 3))}
    for k in out:
        if own.get(k) is not None:
            out[k] = own[k]
    out["loop"] = own.get("loop") if out["mode"] != "lead" else None      # (a lead over everyone has its own rounds)
    out["parallel"] = max(1, min(MAX_PARALLEL, int(out["parallel"])))
    out["lead_rounds"] = max(1, min(6, int(out["lead_rounds"])))
    return out


# what a running team's workers are doing (the page's Watch panel): the harness events worth showing, each cut short
ACTIVITY_KINDS = {"start", "narrate", "say", "code", "output", "question", "done"}
ACTIVITY_CHARS = 1200


SHARE_FLOOR = 0.25   # a worker's share of the team's time left: never less than this much of it (nor all of it)
SHARE_RESERVE = 30   # seconds kept back from the last share, for the run to end cleanly


def _isolate(h: Any) -> None:
    """A team's harness: each of its turns starts fresh. Its workers get what the team hands them (the request, their
    part, upstream answers and files, TEAM.md, SPEC.md), not the previous worker's conversation, which the chat's
    follow-up rules carried to every turn after the first: measured live, team workers sent ~50k tokens a model call
    against 9-33k for one assistant on the same tasks, and fresh context per worker is what teams are for."""
    try:
        h.isolated = True
    except Exception:  # noqa: BLE001
        pass


def _working(h: Any, step: dict, deadline: float | None = None, seat: Any = None) -> None:
    """Mark harness `h` as working for this step's node, so the events it sends are put under that node, and give it
    the node's deadline (its worker sees the clock and finishes in time) and its seat at the team's board, if any."""
    try:
        h.bp_node = {"id": step["id"], "title": step.get("title", "")}
        h.deadline = deadline
        h.team = seat
    except Exception:  # noqa: BLE001
        pass


def activity(kind: str, data: dict, node: dict | None) -> dict | None:
    """One harness event as a line of a team's activity: -> {node, title, kind, persona, step, text, ts[, error]}, or
    None for the events not worth showing (token counts, memory, routing, timings)."""
    if kind not in ACTIVITY_KINDS or not isinstance(data, dict):
        return None
    task = data.get("task")
    persona = data.get("persona") or getattr(task, "to", "") or ""
    if kind == "code":
        text = data.get("code")
    elif kind == "output":
        text = data.get("output")
    elif kind == "question":
        text = (data.get("question") or {}).get("question")
    elif kind == "start":
        if getattr(task, "parent", None) is not None:
            return None                     # (a hand-off's own start: its steps say enough)
        text = f"started ({data.get('model', '?')})"
    elif kind == "done":
        if getattr(task, "parent", None) is not None:
            return None
        text = getattr(data.get("result"), "answer", "") or "(finished)"
    else:
        text = data.get("text")
    text = str(text or "").strip()
    if not text:
        return None
    if len(text) > ACTIVITY_CHARS:
        text = text[:ACTIVITY_CHARS] + f"\n... ({len(text) - ACTIVITY_CHARS} more characters)"
    out = {"node": (node or {}).get("id", ""), "title": (node or {}).get("title", ""), "kind": kind,
           "persona": str(persona), "step": data.get("step") or 0, "text": text, "ts": time.time()}
    if kind == "output" and data.get("error"):
        out["error"] = True
    return out


def _so_far(results: list[dict]) -> str:
    """What a lead's team finished before the time ran out: each worker's latest good answer (the run keeps it
    instead of ending with nothing, as a 150-minute game build did)."""
    last: dict[str, str] = {}
    for r in results:
        if r.get("status") == "ok" and r.get("answer"):
            last[r["worker"]] = r["answer"]
    if not last:
        return ""
    return "[Stopped at the time limit. What the team had finished:]\n\n" + "\n\n".join(
        f"[{w}]\n{a}" for w, a in last.items())


def run_blueprint(bp: dict, request: str, get: Callable[[int], dict | None],
                  make_harness: Callable[[Callable[[str, dict], None]], Any] | None = None,
                  cancel: threading.Event | None = None, timeout: float = 3600.0,
                  on_step: Callable[[dict], None] | None = None, cfg: dict | None = None, depth: int = 0,
                  harness: Any = None, team_dir: Path | None = None,
                  on_activity: Callable[[dict], None] | None = None, seat: Any = None, lender: Any = None) -> dict:
    """Do one blueprint: -> {status, answer, error, session, sessions, nodes[, check]}. `get(bid)` looks a block up;
    `make_harness(on_event)` builds a harness (the first is the team's session; with `parallel` over 1, one more per extra
    worker side by side, each in a session of its own but the same team folder) - or `harness` is one already running, which is how
    a block node keeps the team's session; `on_step(step)` is called as each node starts and ends; `on_activity(item)` with
    what a worker is doing as it does it (see `activity`), so a running team can be watched. `seat`: the
    team board seat of the block this run is (its workers speak and listen as that block); `lender`: the run whose lanes nobody
    is on this block may use for its own workers. Never raises."""
    cfg = {**DEFAULTS, **(cfg or {})}
    cancel = cancel if cancel is not None else threading.Event()
    made: list[Any] = []          # every harness this run built (closed at the end)
    live: list[Any] = []          # every harness at work (Stop and the time limit cancel them all)
    timed_out = threading.Event()

    def on_note(n: dict) -> None:   # (a line on the team's board, for the page)
        if on_activity is not None:
            on_activity({"node": n["from"].split("/")[0], "title": n["title"], "kind": "board" if n["kind"] == "note" else "clash", "persona": "",
                         "step": 0, "text": n["text"], "files": n["files"], "n": n["n"], "ts": n["ts"]})

    def build() -> Any:
        holder: dict[str, Any] = {}

        def on_event(kind: str, data: dict) -> None:
            if kind == "question" and holder.get("h") is not None:   # nobody to ask: carry on
                try:
                    holder["h"].answer(data["question"]["id"], data["question"]["options"][0]
                                       if data["question"].get("kind") == "location" else NOBODY + standing.block())
                except Exception:  # noqa: BLE001
                    pass
            if on_activity is not None:
                item = activity(kind, data, getattr(holder.get("h"), "bp_node", None))
                if item is not None:
                    try:
                        on_activity(item)
                    except Exception:  # noqa: BLE001
                        pass
        h = holder["h"] = make_harness(on_event)
        _isolate(h)
        made.append(h)
        live.append(h)
        return h
    t_start = time.time()
    try:
        h = harness if harness is not None else build()
        if harness is not None:
            live.append(h)
            _isolate(h)

        def stop_all(why: threading.Event | None = None) -> None:
            if why is not None:
                why.set()
            for x in list(live):
                try:
                    x.cancel()
                except Exception:  # noqa: BLE001
                    pass
        timer = threading.Timer(timeout, stop_all, (timed_out,))
        timer.daemon = True
        timer.start()
        done = threading.Event()

        def watch() -> None:   # the Stop button
            while not done.is_set():
                if cancel.wait(0.5):
                    stop_all()
                    return
        threading.Thread(target=watch, name="blueprint-stop", daemon=True).start()
        run = _Run(bp, request, get, h, build if (harness is None and make_harness is not None) else None, cancel, cfg,
                   on_step, depth, timed_out, t_start, team_dir if team_dir is not None else _team_dir(h), on_note, seat,
                   lender)
        try:
            out = run.lead() if run.opts["mode"] == "lead" else run.graph()
        finally:
            timer.cancel()
            done.set()
        out["session"] = h.session
        if run.board is not None and run.board.notes:
            out["board"] = run.board.notes
        out["sessions"] = [x.session for x in [h] + [m for m in made if m is not h]]
        return out
    except Exception as e:  # noqa: BLE001 - a broken blueprint is an error result, not a dead server
        return {"status": "error", "answer": "", "error": f"{type(e).__name__}: {e}", "session": "", "nodes": []}
    finally:
        # the harnesses this run built go out of scope as it ends: close them, or the MCP servers they started stay
        # running, one set per run ever made
        for x in made:
            try:
                x.close()
            except Exception:  # noqa: BLE001
                pass


def _title(n: dict) -> str:
    return n["title"] or n["persona"] or n["id"]


def _below(nid: str, edges: list[dict]) -> set[str]:
    """Every node downstream of `nid` (it included): what must work again when it is redone."""
    out, stack = set(), [nid]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        stack += [e["to"] for e in edges if e["from"] == cur]
    return out


CHECK_RUN = (
    "How to check: RUN the work before you judge it. Code: run it, and its tests if there are any (write a quick one "
    "if there are none) on the inputs the request names. A web page or game: load it in the browser tool (or "
    "headless), click or press through what the request asks for, and read the console for errors. Files: open them "
    "and compare them with what was asked (sizes, counts, names, contents). Writing: quote the lines that meet each "
    "requirement. Do not change, fix or add any file of the team's: you only look (a quick test of your own goes "
    "in your own folder).\n"
    "Reach EVERY part, not only the start: a game's every level, its boss (it can be hurt and beaten) and its end "
    "screens; an app's every page and flow. Use the work's own hooks (a level select, a debug flag, its state object) "
    "when playing there would take too long. Work made by several workers breaks where the parts meet: a flag one "
    "sets that another never reads, a file one writes under a name another never asks for, a state nothing leaves. "
    "Test there: each level shows its own art, the boss wakes, takes damage and dies, every screen can be reached "
    "and left.\n"
    "Then answer: the first line exactly `VERDICT: PASS` or `VERDICT: FIX <worker title>` (the earliest worker at "
    "fault), then one line per requirement of the request: `- [x] <requirement> - <evidence: the command you ran and "
    "what it printed, or the quoted line>` or `- [ ] <requirement> - <what is wrong>`. PASS only when every "
    "requirement has evidence you saw yourself this turn; an answer or note saying it works is not evidence. After a "
    "FIX, say what the worker must do. A small flaw that does not stop the request being met is a PASS; list it.")


def _check_prompt(request: str, bp: dict, answer: str, team_dir: Path | None, mode: str = "run") -> str:
    cast = "\n".join(f"- {_title(n)}: {n['desc'].strip()[:300] or '(no part described)'}" for n in bp["nodes"])
    return "\n\n".join(x for x in [
        "You are the checker of a blueprint team's work. Do not do or fix the work yourself: judge it.",
        f"The user's request:\n{request.strip()}",
        f"The workers and their parts:\n{cast}",
        f"What the last workers answered:\n{answer.strip()[:6000] or '(nothing)'}",
        (f"The team's folder: {team_dir} (its notes: {team_dir / TEAM_NOTES}). Look at the actual files: an answer "
         f"that says a file was made is not proof that it was." if team_dir is not None else ""),
        CHECK_RUN if mode == "run" else
        ("Check the work against the request, every requirement in it, and each worker's part. Then answer with a first "
         "line that is exactly `VERDICT: PASS` when the request is met, or `VERDICT: FIX <worker title>` naming the one "
         "worker whose part must be redone (the earliest one at fault), followed by what is wrong and what to do about "
         "it. A small flaw that does not stop the request being met is a PASS; say it on the next line."),
    ] if x)


def _verdict(text: str, nodes: dict[str, dict]) -> tuple[str, str | None, str]:
    """-> ('pass' | 'fix' | 'unclear', the node to redo, the checker's note)."""
    import re as _re
    m = _re.search(r"VERDICT:\s*(PASS|FIX)\b[ \t:]*([^\n]*)", text or "", _re.I)
    if not m:
        return "unclear", None, (text or "").strip()[:1500]
    note = (text[m.end():].strip() or m[2].strip())[:1500]
    if m[1].upper() == "PASS":
        return "pass", None, note
    who = m[2].strip().strip("*`'\"[]<>").lower()
    head = _re.split(r"\s+[-–—]\s+|[:;,.(]", who, maxsplit=1)[0].strip().strip("*`'\"[]<>")
    for nid, n in nodes.items():                       # (the title, or the id, as named; then a title it starts with)
        if who in (_title(n).lower(), nid.lower()) or head in (_title(n).lower(), nid.lower()):
            return "fix", nid, note
    for nid, n in nodes.items():
        if who and (who.startswith(_title(n).lower()) or _title(n).lower().startswith(who)):
            return "fix", nid, note
    return "fix", None, note


def _loop_verdict(text: str) -> str:
    """'pass' | 'again' | '' (it does not say). Several say it (a panel with no lead): one AGAIN is enough."""
    import re as _re
    said = [v.upper() for v in _re.findall(r"VERDICT\W{1,6}(PASS|AGAIN|FIX|FAIL)\b", text or "", _re.I)]
    return "" if not said else "pass" if all(v == "PASS" for v in said) else "again"


def _team_dir(h) -> Path | None:
    d = getattr(h, "session_dir", None)
    if d is None:
        return None
    try:
        p = Path(d) / "team"
        p.mkdir(parents=True, exist_ok=True)
        return p
    except OSError:
        return None


def _lead_prompt(request: str, cast: list[dict], results: list[dict], team_dir: Path | None, rnd: int, rounds: int,
                 cap: int, hint: str, problem: str = "", part: str = "", inputs: list | None = None,
                 at_once: int = LEAD_ASSIGN) -> str:
    """What the lead is told each round: the request, its team, what was done so far, and how to answer."""
    team = "\n".join(f"- {_title(n)} ({n['persona'] or ('block' if n['kind'] == 'block' else 'Jev routes')}): "
                     f"{n['desc'].strip()[:400] or '(no part described: use it as you see fit)'}" for n in cast)
    done = _share([(f"{r['worker']} - brief: {r['brief'][:300]}" + (" [FAILED]" if r["status"] != "ok" else ""),
                    r["answer"] or r["error"] or "(no answer)") for r in results], cap) if results else []
    last = rnd >= rounds
    parts = [
        "You are the lead of a team of assistants. You do not do the work yourself: you plan it, give each worker a "
        "brief, read what they produced, and decide what happens next, until the user's request is met.",
        f"The user's request:\n{request.strip()}",
        f"Your team (give work only to these, by their exact name):\n{team}",
    ]
    if part.strip():
        parts.append(f"Your own part in the workflow:\n{part.strip()}")
    ins = [(t, a.strip()) for t, a in (inputs or []) if a and a.strip()]
    if ins:
        parts.append("What the workers wired into your team produced (your team's inputs):\n\n"
                     + "\n\n".join(f"[{t}]\n{a}" for t, a in _share(ins, cap)))
    if hint:
        parts.append(f"The order the user drew for them (a suggestion, not a rule):\n{hint}")
    if done:
        parts.append("What your workers produced so far:\n\n" + "\n\n".join(f"[{t}]\n{a}" for t, a in done))
    if team_dir is not None:
        parts.append(f"The team's folder, where every file is: {team_dir} (its notes: {team_dir / TEAM_NOTES}). Look "
                     f"at the files to judge the work: a worker saying a file is right is not proof that it is.")
    if problem:
        parts.append(f"Your last answer could not be used: {problem}")
    parts.append(
        f"This is round {rnd} of at most {rounds}. Answer with one JSON object in a ```json block, and nothing after it:\n"
        '- to give out work: {"assign": [{"worker": "<name>", "brief": "<the objective, exactly what to produce '
        '(files, with names, in the team folder), what is not their job, and every requirement of the user\'s that '
        'belongs to it>"}]} - at most ' f'{at_once} at once. ' 'The briefs of one answer are done side by side, without seeing each '
        "other: only put together work that does not depend on the rest; work that needs another's result goes in a "
        "later round.\n"
        '- when the request is met (check the files, not only what the workers said): {"done": true, "answer": '
        '"<the final answer for the user: what was made, with paths>"}'
        + ("\nThis is the last round: answer with done now, saying plainly anything that is still not met." if last
           else ""))
    return "\n\n".join(parts)


def _lead_answer(text: str) -> dict | None:
    """The lead's JSON: the last ```json block, else the last {...} in its answer. None when there is none."""
    import re as _re
    blocks = _re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", _re.S)
    cands = blocks[::-1] or _re.findall(r"(\{.*\})", text or "", _re.S)[::-1]
    for c in cands:
        try:
            d = json.loads(c)
        except ValueError:
            continue
        if isinstance(d, dict) and ("assign" in d or "done" in d):
            return d
    return None


class _Run:
    """One blueprint at work. `graph()`: the nodes in the drawn order (ready branches side by side when `parallel` > 1;
    a failed node skips only what is downstream of it when `on_fail` is skip), then the check. `lead()`: a lead turn
    plans, gives the nodes briefs, reads what they made and decides the next round, until it says done."""

    def __init__(self, bp, request, get, h, build, cancel, cfg, on_step, depth, timed_out, t_start, team_dir, on_note=None,
                 seat=None, lender: "_Run | None" = None):
        self.bp, self.request, self.get, self.h, self.build = bp, request, get, h, build
        self.cancel, self.cfg, self.on_step, self.depth = cancel, cfg, on_step, depth
        self.timed_out, self.t_start, self.team_dir = timed_out, t_start, team_dir
        self.opts = options(bp, cfg)
        # The lanes are the top run's. A block starts in the session of its node and puts its own workers side by side in
        # lanes nobody is on: a review panel at the end has them all, and together it is never more than the team's `parallel`.
        self.lanes = lender.lanes if lender is not None else self
        if lender is not None:
            self.opts["parallel"] = min(self.opts["parallel"], self.lanes.opts["parallel"])
        elif self.build is None or depth > 0:
            self.opts["parallel"] = 1
        # workers side by side hear each other on the team's board (jevh/team_board.py), a block's too (there they are
        # `<the block>/<the worker>`); a block that works one at a time speaks as the block, from its seat
        self.seat, wide = seat, self.opts["parallel"] > 1 and self.opts["board"]
        self.board = None if not wide else Board(team_dir, on_note) if lender is None else seat.board if seat is not None else None
        self.at_board = f"{seat.id}/" if seat is not None else ""
        self.nodes = {n["id"]: n for n in bp["nodes"]}
        self.seq = order(bp["nodes"], bp["edges"])
        self.incoming: dict[str, list[str]] = {nid: [] for nid in self.seq}
        for e in bp["edges"]:
            self.incoming[e["to"]].append(e["from"])
        self.team = teams(bp["nodes"], bp["edges"]) if self.opts["mode"] != "lead" else {}
        self.member_of = {m: lid for lid, ms in self.team.items() for m in ms}
        self.loop, self.pass_no = self.opts["loop"], 1
        self.passes = self.loop["passes"] if self.loop else 1
        self.review, self.earlier = "", {}   # what the last pass's review said; what each node answered in the last pass
        self.again: set[str] = set()         # the nodes that work every pass: from the loop's start to its reviewer
        self.after: set[str] = set()         # and those downstream of them, which wait until the loop is over
        if self.loop:
            down = _below(self.loop["to"], bp["edges"])
            self.again = {n for n in down if self.loop["from"] in _below(n, bp["edges"])}
            self.after = down - self.again
            for n in list(self.again):
                self.again |= self._team_of(n)
            self.after -= self.again
        self.answers: dict[str, str] = {}
        self.files: dict[str, list[tuple[str, int, str]]] = {}   # what each node made or changed in the team folder
        self.log: list[dict] = []
        self.status, self.error = "ok", ""
        self._lock = threading.Lock()
        self._idle = list(range(1, self.opts["parallel"]))   # lanes nobody is on (0 is the run's own harness)
        self._spare: dict[int, Any] = {}     # lane -> its harness, for side-by-side work, made as they are needed
        self._spare_lock = threading.Lock()  # (lanes start together: built one after another, exactly one each)

    # -- plumbing ---------------------------------------------------------------------------
    def stopped(self) -> bool:
        return self.cancel.is_set() or self.timed_out.is_set()

    def share(self, nid: str | None = None) -> float:
        """The deadline for the turn about to start: its part of the time left, by `weight` (default 1) against the work
        still to do one after another (`_ahead`), but at least SHARE_FLOOR of it, so one worker cannot spend the whole
        team's time (live: a QA worker told to "try to break the game" ran 114 of the run's 150 minutes and the run ended
        with nothing)."""
        end = self.t_start + float(self.cfg["timeout_minutes"]) * 60
        now = time.time()
        left = end - now
        mine = self._weight(nid) if nid is not None else 1.0
        ahead, later = self._ahead(), self._later()
        part = ahead / (ahead + later) if ahead and later else 1.0     # (a loop: each pass has its own, or the first takes it all)
        share = left * part * max(mine / max(1.0, mine, ahead), SHARE_FLOOR)
        return now + max(60.0, min(left - SHARE_RESERVE, share))

    def _weight(self, nid: str) -> float:
        n = self.nodes.get(nid)
        if n is None:
            return 1.0
        return float(n.get("weight", 1)) * (self._block_length(n["block"]) if n["kind"] == "block" else 1.0)

    def _block_length(self, bid: int) -> float:
        """How long a block takes, in weights: its own waves, those of its loop once for each pass."""
        bp = self.get(bid) if self.get is not None and self.depth < 4 else None
        if bp is None:
            return 1.0
        r = _Run(bp, "", self.get, None, None, self.cancel, self.cfg, None, self.depth + 1, self.timed_out, self.t_start, None,
                 lender=self)
        return max(1.0, r._waves(set(r.seq), {}) + (r.passes - 1) * r._waves(r.again, {}))

    def _team_of(self, nid: str) -> set[str]:
        return {x for m in self.team.get(nid, []) for x in {m} | self._team_of(m)}

    def _ahead(self) -> float:
        """How long the work still to do is, in weights (with a loop: in this pass), and the check (1)."""
        if self.loop:
            return self._waves(set(self.seq) - self.after if self._looping else self.after, self.answers)
        return self._waves(set(self.seq), self.answers) + (1.0 if self.opts["check"] and self.depth == 0 else 0.0)

    def _later(self) -> float:
        """...and after this pass: the passes that may still come, and what waits for the loop to be over."""
        if not self.loop or not self._looping:
            return 0.0
        return (self.passes - self.pass_no) * self._waves(self.again, {}) + self._waves(self.after, {})

    def _waves(self, ids: set[str], done: Any) -> float:
        """How long these nodes take, in weights, without those `done`: the waves `run_nodes` will make of the nodes with no answer yet,
        each as long as its heaviest node (nodes side by side spend the same minutes, not each their own: counted one by
        one, four parts at once got a quarter of the time each and most of the run was left over)."""
        width, lead_mode = self.opts["parallel"], self.opts["mode"] == "lead"

        def packed(costs: list[float], lanes: int) -> float:
            costs = [c for c in costs if c > 0]
            return sum(max(costs[i:i + lanes]) for i in range(0, len(costs), lanes))

        def cost(n: str, lanes: int) -> float:      # (a leader: its own turns, then its team's)
            return (0.0 if n in done else self._weight(n)) + packed([cost(m, 1) for m in self.team.get(n, [])], lanes)

        if lead_mode:                               # (side by side, the lead's own reading counts too: it comes between)
            return packed([cost(n, 1) for n in self.seq], width) + (1.0 if width > 1 else 0.0)

        def top(n: str) -> str:
            while n in self.member_of:
                n = self.member_of[n]
            return n
        waits: dict[str, set[str]] = {n: set() for n in self.seq if n not in self.member_of and n in ids}
        for n in self.seq:
            if top(n) not in waits:
                continue
            waits[top(n)] |= {top(u) for u in self.incoming[n]} - {top(n)}
        todo = [n for n in waits if cost(n, 1) > 0]
        total = 0.0
        while todo:
            wave = [n for n in todo if not waits[n] & set(todo)][:width] or todo[:1]
            spare = 1 + (width - len(wave)) // len(wave)      # (a leader's team takes the lanes its wave leaves free)
            total += max(cost(n, spare) for n in wave)
            todo = [n for n in todo if n not in wave]
        return total

    def emit(self, step: dict) -> None:
        if self.on_step:
            try:
                self.on_step(dict(step))
            except Exception:  # noqa: BLE001
                pass

    def add(self, step: dict) -> dict:
        if self.loop:
            step.setdefault("pass", self.pass_no)
        with self._lock:
            self.log.append(step)
        self.emit(step)
        return step

    def mark(self, nid: str, status: str, why: str = "") -> None:
        self.add({"id": nid, "title": _title(self.nodes[nid]), "status": status, "answer": "", "error": why,
                  "seconds": 0.0})

    def fail(self, status: str, error: str) -> None:
        with self._lock:
            if status == "cancelled" or self.status == "ok":
                self.status, self.error = status, self.error or error

    def over(self) -> bool:
        return self.stopped() or self.status == "cancelled" or (self.status == "error" and self.opts["on_fail"] == "stop")

    def harness_for(self, slot: int) -> Any:
        if slot == 0 or self.build is None:
            return self.h
        with self._spare_lock:
            if slot not in self._spare:
                self._spare[slot] = self.build()
            return self._spare[slot]

    # -- one worker ---------------------------------------------------------------------------
    def work(self, nid: str, h, prompt_node: dict | None = None, upstream: list | None = None,
             feedback: str = "", redo: bool = False) -> dict:
        """One node's turn (or a block's run, or a lead node leading its team) on harness `h`. -> its step, in the log."""
        if self.board is None:
            return self._work(nid, h, prompt_node, upstream, feedback, redo, self.seat)
        seat = self.board.sit(self.at_board + nid, _title(self.nodes[nid]))
        try:
            return self._work(nid, h, prompt_node, upstream, feedback, redo, seat)
        finally:
            self.board.leave(seat)

    def _work(self, nid: str, h, prompt_node: dict | None, upstream: list | None, feedback: str, redo: bool, seat) -> dict:
        if nid in self.team:
            return self.lead_node(nid, h, brief=(prompt_node or {}).get("brief", ""), feedback=feedback, redo=redo, seat=seat)
        node = prompt_node or self.nodes[nid]
        step = self.add({"id": nid, "title": _title(self.nodes[nid]), "status": "running", "answer": "", "error": "",
                         "seconds": 0.0, **({"redo": True} if redo else {})})
        t0 = time.time()
        before = _snapshot(self.team_dir)
        try:
            if node["kind"] == "block":
                other = self.get(node["block"]) if self.depth < 4 else None
                if other is None:
                    raise BlueprintError(f"block node '{nid}' points at a blueprint that is not there")
                req = self.request if prompt_node is None else \
                    f"{self.request}\n\nYour brief from the team's lead:\n{node['desc']}"
                note = self.pass_note(nid)
                req += f"\n\n{note}" if note else ""
                # (its workers share out the block's part of the time: they used to be told the whole team's, counted from
                # the block's own start, so a review panel could spend what the nodes after it needed)
                mine = {**self.cfg, "timeout_minutes": max(1.0, (self.share(nid) - time.time()) / 60)}
                sub = run_blueprint(other, req, self.get, cancel=self.cancel,
                                    timeout=timeout_left(self.cfg, self.t_start), cfg=mine, depth=self.depth + 1,
                                    harness=h, team_dir=self.team_dir, seat=seat, lender=self)
                step.update(status=sub["status"], answer=sub["answer"], error=sub["error"], nodes=sub.get("nodes", []))
            else:
                if upstream is None:
                    upstream = [(_title(self.nodes[u]), self.answers.get(u, "")) for u in self.incoming[nid]]
                prompt = _node_prompt(self.request, node, upstream, _context_cap(self.cfg), self.team_dir, feedback,
                                      self.answers.get(nid, "") if feedback else "",
                                      [(_title(self.nodes[u]), self.files.get(u, [])) for u in self.incoming[nid]]
                                      if prompt_node is None else None, self.opts.get("accept", False), self.pass_note(nid))
                _working(h, step, self.share(nid), seat)
                r = h.turn(prompt, force=node["persona"] or None, model=node.get("model"))
                lead = r.tasks[0] if r.tasks else None
                step["answer"] = r.answer or ""
                if self.timed_out.is_set():
                    step["status"] = "error"
                    step["error"] = f"stopped after {int(self.cfg['timeout_minutes'])} minutes (blueprint.timeout_minutes)"
                elif r.cancelled or self.cancel.is_set():
                    step["status"] = "cancelled"
                elif lead is not None and lead.status in ("failed", "rejected"):
                    step["status"] = "error"
                    step["error"] = "the assistant could not do it"
                else:
                    step["status"] = "ok"
                    if step["answer"].lstrip().upper().startswith("BLOCKED"):
                        step["blocked"] = True   # (it went on with what it assumed: the check reads it)
        except Exception as e:  # noqa: BLE001 - a broken node is a failed step, and says why
            step["status"] = "error"
            step["error"] = f"{type(e).__name__}: {e}"
        step["seconds"] = round(time.time() - t0, 1)
        # (two branches side by side share the folder: each is credited with what appeared while it worked)
        made = _made(before, _snapshot(self.team_dir))
        if redo:   # (a redo adds to what the first go made: the workers after it should see both)
            made = sorted({p: (p, n, how) for p, n, how in self.files.get(nid, []) + made}.values())
        self.files[nid] = made
        self.emit(step)
        return step

    def side_by_side(self, jobs: list[Callable[[Any], dict]], h: Any = None) -> list[dict]:
        """Do these jobs (independent of each other) `parallel` at a time, each lane on a harness of its own. -> their
        steps, in the order given. `h`: the harness of the lead node that gives them out. It is idle meanwhile, so the
        first lane is on it, and the others take only harnesses nobody is on: a lead and its team at work beside other
        nodes never share one with them, and all together are never more than `parallel` at once."""
        width, base, own = self.opts["parallel"], h or self.h, self.lanes
        if width <= 1 or len(jobs) <= 1:
            return [fn(base) for fn in jobs]
        with own._lock:
            extra = [own._idle.pop(0) for _ in range(min(width, len(jobs)) - 1) if own._idle]
        out: dict[int, dict] = {}
        q: queue.Queue = queue.Queue()
        for i, fn in enumerate(jobs):
            q.put((i, fn))

        def lane(slot: int) -> None:
            try:
                h = own.harness_for(slot) if slot else base
            except Exception:  # noqa: BLE001 - a lane that cannot get a harness leaves its jobs to the others
                return
            while True:
                try:
                    i, fn = q.get_nowait()
                except queue.Empty:
                    return
                try:
                    out[i] = fn(h)
                except Exception as e:  # noqa: BLE001
                    out[i] = {"status": "error", "answer": "", "error": f"{type(e).__name__}: {e}"}
        lanes = [threading.Thread(target=lane, args=(s,), name=f"blueprint-lane-{s}", daemon=True)
                 for s in [0, *extra]]
        for t in lanes:
            t.start()
        for t in lanes:
            t.join()
        with own._lock:
            own._idle += extra
        for i, fn in enumerate(jobs):          # (whatever a dead lane left)
            if i not in out:
                out[i] = fn(base)
        return [out[i] for i in range(len(jobs))]

    # -- the drawn order ---------------------------------------------------------------------
    def run_nodes(self, ids: list[str], feedback: dict[str, str], redo: bool = False) -> bool:
        """Run these nodes, each once every node wired into it (among `ids`) is ok: in waves of up to `parallel` ready
        nodes side by side. A failed node ends the run (`on_fail: stop`) or skips only what is downstream of it
        (`skip`), and the other branches go on. -> False when the run is over (stopped, or failed under stop)."""
        todo = [n for n in self.seq if n in ids]
        state: dict[str, str] = {}

        def ready() -> list[str]:
            return [n for n in todo if n not in state and all(state.get(u) == "ok" for u in self.incoming[n] if u in ids)]

        while True:
            if self.over():
                for n in todo:
                    if n not in state:
                        state[n] = "cancelled"
                        self.mark(n, "cancelled", "stopped" if self.cancel.is_set() else (self.error or "the run ended"))
                if self.stopped() and self.status == "ok":
                    self.fail("cancelled" if self.cancel.is_set() else "error",
                              "stopped" if self.cancel.is_set() else
                              f"stopped after {int(self.cfg['timeout_minutes'])} minutes")
                break
            while True:                        # (a lead's team waits for its lead: it runs when it is given work -
                held = [n for n in ready() if n in self.member_of]   # and a member may lead a team of its own)
                if not held:
                    break
                for n in held:
                    state[n] = "ok"
            wave = [n for n in ready() if n not in self.member_of][:self.opts["parallel"]]
            if not wave:
                for n in todo:                 # (left waiting on a node that failed: skipped, not run)
                    if n not in state:
                        state[n] = "skipped"
                        self.mark(n, "skipped", "a node it waits on did not finish")
                break
            for n in wave:
                state[n] = "running"
            if self.board is not None and len(wave) > 1:
                self.board.expect([(self.at_board + n, _title(self.nodes[n]), self.nodes[n]["desc"]) for n in wave])
            steps = self.side_by_side([lambda h, n=n: self.work(n, h, feedback=feedback.get(n, ""), redo=redo or n in feedback)
                                       for n in wave])
            for n, st in zip(wave, steps):
                self.answers[n] = st.get("answer") or self.answers.get(n, "")   # (a redo cut short keeps the last)
                state[n] = st["status"]
                if st["status"] == "cancelled":
                    self.fail("cancelled", st.get("error") or "stopped")
                elif st["status"] != "ok":
                    self.fail("error", f"{_title(self.nodes[n])}: {st.get('error') or 'failed'}")
                    if self.opts["on_fail"] == "skip":
                        for d in todo:
                            if d != n and d not in state and d in _below(n, self.bp["edges"]):
                                state[d] = "skipped"
                                self.mark(d, "skipped", f"{_title(self.nodes[n])} failed")
        return not self.over()

    def outs(self) -> list[str]:
        return [nid for nid in self.seq if not any(e["from"] == nid for e in self.bp["edges"])] or self.seq[-1:]

    def final(self) -> str:
        return "\n\n".join(f"[{_title(self.nodes[nid])}]\n{self.answers[nid]}" for nid in self.outs()
                           if self.answers.get(nid))

    def graph(self) -> dict:
        """The drawn order, then (the top blueprint, `check` on, every node ok) the check: a FIX redoes the worker it
        names and every worker after it, and checks again, at most `check_retries` times. With a loop its reviewer is the
        check: the nodes of the loop work pass after pass until the review says PASS."""
        if self.loop:
            return self.looped()
        check: dict | None = None
        if self.run_nodes(self.seq, {}) and self.status == "ok" and self.depth == 0 and self.opts["check"] \
                and not self.stopped():
            tries = 0
            while True:
                step = self.add({"id": CHECK_ID, "title": "Check", "status": "running", "answer": "", "error": "",
                                 "seconds": 0.0})
                t0 = time.time()
                try:
                    _working(self.h, step, self.share())
                    r = self.h.turn(_check_prompt(self.request, self.bp, self.final(), self.team_dir, self.opts["check_mode"]),
                                    force=self.cfg.get("check_persona") or None)
                    verdict, who, note = _verdict(r.answer or "", self.nodes)
                    step.update(status="cancelled" if (r.cancelled or self.cancel.is_set()) else "ok",
                                answer=r.answer or "")
                except Exception as e:  # noqa: BLE001 - a check that breaks is noted, it does not undo the work
                    verdict, who, note = "unclear", None, f"the check could not run: {type(e).__name__}: {e}"
                    step.update(status="error", error=note)
                step["seconds"] = round(time.time() - t0, 1)
                step["verdict"] = verdict
                self.emit(step)
                check = {"verdict": verdict, "node": _title(self.nodes[who]) if who else None, "note": note,
                         "retries": tries}
                if verdict != "fix" or who is None or tries >= int(self.cfg.get("check_retries", 1)) or self.stopped():
                    break
                tries += 1
                who = self.member_of.get(who, who)      # (a lead's worker is redone by its lead)
                check["node"] = _title(self.nodes[who])
                redo = [nid for nid in self.seq if nid in _below(who, self.bp["edges"])]
                if not self.run_nodes(redo, {who: note}) or self.status != "ok":
                    break
        answer = self.final()
        if check is not None and check["verdict"] != "pass":
            answer += ("\n\n[Check] " + ("not met" if check["verdict"] == "fix" else "unclear")
                       + (f" ({check['node']}, after {check['retries']} redo)" if check["node"] else "")
                       + f": {check['note']}")
        skipped = [s["title"] for s in self.log if s["status"] == "skipped"]
        error = self.error
        if skipped and self.status == "error":
            error = f"{error}; skipped after it: {', '.join(dict.fromkeys(skipped))}"
        out = {"status": self.status if self.log else "error", "answer": answer, "error": error, "session": "",
               "nodes": self.log}
        if check is not None:
            out["check"] = check
        return out

    # -- a loop ------------------------------------------------------------------------------
    _looping = True      # (until the last pass is over)

    def pass_note(self, nid: str) -> str:
        """What a loop adds to a node's prompt: that this is another pass over work that is there, what the review said and
        what to do about it; and, for the reviewer, how to say whether there should be another."""
        if not self.loop or nid not in self.again:
            return ""
        first, last, out = self.loop["to"], self.loop["from"], []
        if self.pass_no > 1:
            cap = _context_cap(self.cfg)
            text = self.review.strip()
            text = text if len(text) <= cap else text[:cap].rstrip() + "\n[... cut here]"
            where = f" (every review so far: {self.team_dir / REVIEWS})" if self.team_dir is not None else ""
            out.append(f"This is pass {self.pass_no} of at most {self.passes}. The work of the pass before is still in the team "
                       "folder: open it and improve it. Do not start over, and keep what works.")
            out.append(f"The review of the last pass{where}:\n{text}")
            others = [_title(self.nodes[n]) for n in self.seq if n in self.again and n not in (first, last)
                      and n not in self.member_of]
            if nid == first:
                out.append("You start this pass. Deal with every point of the review that is yours to do."
                           + (f" For the others, end your answer with a short list for each by name ({', '.join(others)}): what to "
                              "change, in which file, most important first. They work after you and see your answer. Say so "
                              "when one of them has nothing to change." if others else ""))
            elif nid == last:
                out.append("First check, point by point, whether what the last review asked for was done; then judge the work as "
                           "it is now. Do not ask again for what is done, and do not lower the bar.")
            else:
                out.append("Do what the review and the workers before you ask of your part, the most important first. If nothing is "
                           "asked of you, say so and finish at once.")
            if self.earlier.get(nid, "").strip() and nid not in self.team and self.nodes[nid]["kind"] == "agent":
                out.append(f"Your answer in the last pass, for reference:\n{self.earlier[nid].strip()[:3000]}")
        if nid == last:
            block = self.nodes[nid]["kind"] == "block"
            out.append(LOOP_ASK.format(
                who="This team reviews the work of another team, and its final answer decides" if block else "Your review decides",
                last="This was the last pass: say plainly what is still not right. " if self.pass_no >= self.passes else "")
                + (" Only the one who gives this team's final answer writes that line." if block else ""))
        return "\n\n".join(out)

    def looped(self) -> dict:
        """The drawn order with a loop: up to the reviewer, then again from where the loop starts while the review says so and
        there are passes and time left, then what comes after."""
        reviewer, verdict, why = self.loop["from"], "", ""
        going = self.run_nodes([n for n in self.seq if n not in self.after], {})
        while going and self.status == "ok" and not self.stopped():
            self.review = self.answers.get(reviewer, "")
            verdict = _loop_verdict(self.review) or self._ask_verdict()
            self._keep_review(verdict)
            if verdict == "pass" or self.pass_no >= self.passes:
                break
            left = self.t_start + float(self.cfg["timeout_minutes"]) * 60 - time.time()
            if left < PASS_MIN * (self._waves(self.again, {}) + self._waves(self.after, {})):
                why = "there was no time for another pass"
                break
            self.pass_no += 1
            for n in self.again:
                if n in self.answers:
                    self.earlier[n] = self.answers.pop(n)
            going = self.run_nodes([n for n in self.seq if n in self.again], {}, redo=True)
            for n in self.again:                  # (a pass cut short: what the one before made still stands)
                if n in self.earlier:
                    self.answers.setdefault(n, self.earlier[n])
        self._looping = False
        if going and self.after and self.status == "ok" and not self.stopped():
            self.run_nodes([n for n in self.seq if n in self.after], {})
        n = self.pass_no
        said = {"pass": f"passed on pass {n} of at most {self.passes}",
                "again": f"not passed after {n} pass{'es' if n != 1 else ''}" + (f": {why}" if why else "") + "; the review says "
                         "what is left"}.get(verdict, "")
        answer = self.final()
        if said:
            answer += ("\n\n" if answer else "") + f"[Review by {_title(self.nodes[reviewer])}] {said}"
        return {"status": self.status if self.log else "error", "answer": answer, "error": self.error, "session": "",
                "nodes": self.log, "loop": {"passes": n, "of": self.passes, "verdict": verdict}}

    def _ask_verdict(self) -> str:
        """A review that ends without its VERDICT line: one short question about it. (No clear answer: another pass.)"""
        try:
            _working(self.h, {"id": self.loop["from"], "title": _title(self.nodes[self.loop["from"]])}, time.time() + 90)
            r = self.h.turn("Below is a review of a team's work. Does it say the work is good enough as it is, or that something "
                            "should be fixed first? Do not look at anything else and do no work: answer with one line, exactly "
                            f"`VERDICT: PASS` or `VERDICT: AGAIN`.\n\nThe review:\n{self.review[-6000:]}",
                            force=self.cfg.get("check_persona") or None)
            return _loop_verdict(r.answer or "") or "again"
        except Exception:  # noqa: BLE001 - the loop goes on without it
            return "again"

    def _keep_review(self, verdict: str) -> None:
        if self.team_dir is None:
            return
        try:
            with open(self.team_dir / REVIEWS, "a", encoding="utf-8") as f:
                f.write(f"## Pass {self.pass_no}: {'passed' if verdict == 'pass' else 'to be fixed'}\n\n{self.review.strip()}\n\n")
        except OSError:
            pass

    # -- lead mode ----------------------------------------------------------------------------
    def lead(self) -> dict:
        """Lead mode: one lead over every node of the blueprint (the wires are only a suggested order). Its done answer
        is the run's answer. (No separate check: judging the work is the lead's job.)"""
        hint = " -> ".join(_title(self.nodes[n]) for n in self.seq) if self.bp["edges"] else ""
        status, answer, error = self.lead_loop(self.seq, self.opts["lead_persona"], LEAD_ID, "Lead", part="",
                                               given=[], hint=hint, members_upstream=False)
        if status != "ok":
            self.fail(status, error)
        return {"status": self.status if self.log else "error", "answer": answer, "error": self.error, "session": "",
                "nodes": self.log}

    def lead_node(self, nid: str, h, brief: str = "", feedback: str = "", redo: bool = False,
                  seat=None) -> dict:
        """A node that leads the nodes wired into it: the lead loop over its team, as this node's assistant, with its
        part, any brief or check note it was given, and what its team's own inputs produced. -> its step."""
        node = self.nodes[nid]
        t0 = time.time()
        part = node["desc"].strip()
        if brief:
            part += f"\n\nYour brief from the lead above you:\n{brief}"
        note = self.pass_note(nid)
        part += f"\n\n{note}" if note else ""
        if feedback:
            part += f"\n\nA check of the team's work found a problem with your team's part. Have it fixed:\n{feedback}"
        status, answer, error = self.lead_loop(self.team[nid], node["persona"], nid, _title(node), part=part,
                                               given=[], hint="", members_upstream=True, h=h,
                                               model=node.get("model"), seat=seat)
        step = {"id": nid, "title": _title(node), "status": status, "answer": answer, "error": error,
                "seconds": round(time.time() - t0, 1), "led": [_title(self.nodes[m]) for m in self.team[nid]],
                **({"redo": True} if redo else {})}
        self.add(step)
        return step

    def lead_loop(self, cast_ids: list[str], persona: str | None, sid: str, title: str, part: str,
                  given: list, hint: str, members_upstream: bool, h=None,
                  model: dict | None = None, seat=None) -> tuple[str, str, str]:
        """Rounds of: the lead's turn (plan, or read and decide) -> its briefs done (side by side when `parallel` > 1)
        -> back to the lead, until it says done or its rounds run out. -> (status, answer, error)."""
        h = h or self.h
        cast = [self.nodes[n] for n in cast_ids]
        by: dict[str, str] = {}
        for n in cast:
            by.setdefault(_title(n).lower(), n["id"])
            by.setdefault(n["id"].lower(), n["id"])
        inputs: list[tuple[str, str]] = []
        if members_upstream:      # (what the nodes wired into the team produced: the team's inputs, shown to the lead)
            for m in cast_ids:
                inputs += [(f"{_title(self.nodes[u])} (into {_title(self.nodes[m])})", self.answers.get(u, ""))
                           for u in self.incoming[m] if self.answers.get(u)]
        results: list[dict] = []
        rounds, answer, problem, rnd, asks = self.opts["lead_rounds"], "", "", 1, 0
        at_once = max(LEAD_ASSIGN, self.opts["parallel"])
        while not self.stopped() and asks < rounds + 3:
            asks += 1
            step = self.add({"id": f"{sid}{asks}" if sid == LEAD_ID else sid,
                             "title": f"{title} (leading, {min(rnd, rounds)} of {rounds})", "status": "running",
                             "answer": "", "error": "", "seconds": 0.0})
            t0 = time.time()
            try:
                _working(h, step, self.share(), seat)
                r = h.turn(_lead_prompt(self.request, cast, results, self.team_dir, min(rnd, rounds), rounds,
                                        _context_cap(self.cfg), hint, problem, part=part, inputs=inputs, at_once=at_once),
                           force=persona or None, model=model)
                step.update(answer=r.answer or "", status="cancelled" if (r.cancelled or self.cancel.is_set()) else "ok")
            except Exception as e:  # noqa: BLE001
                step.update(status="error", error=f"{type(e).__name__}: {e}")
            step["seconds"] = round(time.time() - t0, 1)
            if step["status"] != "ok":
                self.emit(step)
                return step["status"], "", step["error"] or "the lead stopped"
            if sid == LEAD_ID:
                self.emit(step)
            else:                         # (a lead node's planning turn: logged as a round, shown as still running)
                step["status"] = "round"
                self.emit({**step, "status": "running"})
            plan = _lead_answer(step["answer"])
            if plan is None:
                if problem:                        # (asked once already: its words are the answer)
                    answer = step["answer"]
                    break
                problem = "it had no ```json block with assign or done in it"
                continue
            if plan.get("done") or not plan.get("assign"):
                answer = str(plan.get("answer") or step["answer"])
                break
            if rnd > rounds:                       # (it gave out work after its last round: its words end it)
                answer = step["answer"]
                break
            jobs, picked, bad = [], [], []
            for a in list(plan.get("assign") or [])[:at_once]:
                if not isinstance(a, dict):
                    continue
                nid = by.get(str(a.get("worker") or "").strip().lower())
                brief = str(a.get("brief") or "").strip()
                if nid is None or not brief:
                    bad.append(str(a.get("worker") or "?"))
                    continue
                node = dict(self.nodes[nid])
                node["brief"] = brief
                node["desc"] = ((node["desc"].strip() + "\n\n") if node["desc"].strip() else "") + \
                    f"Your brief from {title}, the team's lead:\n{brief}"
                ups = None if members_upstream else []
                jobs.append(lambda hh, nid=nid, node=node, ups=ups: self.work(nid, hh, prompt_node=node, upstream=ups))
                picked.append((nid, brief))
            problem = (f"no worker named {', '.join(bad)} on this team (its names: "
                       f"{', '.join(_title(n) for n in cast)})") if bad else ""
            if not jobs:
                continue
            if self.board is not None and len(jobs) > 1:
                self.board.expect([(nid, _title(self.nodes[nid]), brief) for nid, brief in picked])
            for (nid, brief), st in zip(picked, self.side_by_side(jobs, h)):
                self.answers[nid] = st.get("answer") or self.answers.get(nid, "")
                results.append({"worker": _title(self.nodes[nid]), "brief": brief, "status": st["status"],
                                "answer": st.get("answer", ""), "error": st.get("error", "")})
                if st["status"] == "cancelled":
                    return "cancelled", "", "stopped"
            rnd += 1
        if self.stopped():
            return ("cancelled", "", "stopped") if self.cancel.is_set() else \
                ("error", _so_far(results), f"stopped after {int(self.cfg['timeout_minutes'])} minutes")
        if not answer:
            return "error", "", f"{title} never said the work was done"
        return "ok", answer, ""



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
        self._pending: dict[int, int] = {}                          # run id -> bp id: queued here, not started yet
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._stop.clear()
            self.bps.reap()          # runs a dashboard that went away left queued or running
            self._thread = threading.Thread(target=self._loop, name="blueprint-queue", daemon=True)
            self._thread.start()
            threading.Thread(target=self._heart, name="blueprint-beat", daemon=True).start()

    def _heart(self) -> None:
        """Beat this process's runs (queued and running) so no other process reaps them, and reap the ones a dead
        process left (they would read as running forever, and hold up a restart)."""
        while not self._stop.is_set():
            try:
                with self._lock:
                    mine = [rid for rid, _ in self._mine.values()] + list(self._pending)
                self.bps.beat(mine)
                if self.bps.reap() and self.on_change:
                    self.on_change()
            except Exception:  # noqa: BLE001 - never let the heart stop
                pass
            self._stop.wait(BEAT_SECONDS)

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
            self._pending.pop(rid, None)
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
                            out.get("session") or None, out.get("nodes") or [], out.get("board"))
        self.bps.trim()
        if self.on_change:
            self.on_change()
        if self.on_done and bp:
            self.on_done(bp, {**run, **out})

    def run_now(self, bid: int, request: str) -> dict:
        """Queue a blueprint to run with this request. Runs go one at a time: a second ask queues behind the first."""
        bp = self.bps.need(bid)
        rid = self.bps.add_run(bid, request)
        with self._lock:
            self._pending[rid] = bid
        self._q.put((bid, rid))
        self.start()
        if self.on_change:
            self.on_change()
        return {"id": rid, "bp": bp["id"], "name": bp["name"], "request": request, "status": "queued"}

    def stop_run(self, bid: int) -> bool:
        """Stop this blueprint's running run, and cancel its runs still waiting in the queue."""
        with self._lock:
            mine = self._mine.get(bid)
            waiting = [rid for rid, b in self._pending.items() if b == bid]
            for rid in waiting:
                self._pending.pop(rid, None)
        for rid in waiting:     # (_do finds them no longer queued and skips them)
            self.bps.finish_run(rid, "cancelled", error="stopped before it started")
        if mine is not None:
            mine[1].set()
        if waiting and self.on_change:
            self.on_change()
        return mine is not None or bool(waiting)

    def running(self) -> bool:
        """A team is running or waiting, here or in another live process on this workspace (a restart waits)."""
        with self._lock:
            if self._mine or self._pending:
                return True
        self.bps.reap()
        return bool(self.bps.active())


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
            bps.begin_run(rid)
            alive = threading.Event()

            def heart() -> None:   # (so a dashboard on this workspace does not take the run for a dead one)
                while not alive.wait(BEAT_SECONDS):
                    bps.beat([rid])
            threading.Thread(target=heart, name="blueprint-beat", daemon=True).start()
            try:
                out = run_blueprint(bp, args.request, bps.get, lambda oe: Harness(cfg, on_event=oe), cancel,
                                    float(bps.cfg["timeout_minutes"]) * 60, cfg=bps.cfg)
            finally:
                alive.set()
            bps.finish_run(rid, out["status"], out["answer"], out["error"], out["session"] or None, out["nodes"],
                           out.get("board"))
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
