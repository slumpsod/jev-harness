"""Training data: every decision the harness asks for, kept with who answered it and how the turn ended, so the next small
Jev (openjev/laya_bridge.py) can be trained on real requests. Off by default (config `training`), and it stays in
<workspace>/training.db: nothing here sends anything anywhere. Keeping data never changes how a task runs.

What is kept:
  decisions   the state and questions as the model saw them, and the answers. `source` says who answered: jev (the backend,
              Laya in light mode), worker (a check light mode hands off: the task's model, in a fresh prompt with no
              conversation, jevh/light.py) or tool (a tool's own Jev call in the worker's REPL)
  judgements  a second opinion from the strong model on what the small model decided (`paragon training judge`). Laya trained on
              its own answers learns nothing, and the worker never sees what Laya keeps, so without this Laya's own mistakes
              stay invisible
  turns       how each turn ended, and what the user said next: `signal` is a quick read of it (corrected, repeated) and
              `said_wrong` the strong model's. failures.db adds what went wrong (joined on export, not copied)

Judging replaces the one prompt a one-slot server holds, so it only runs with nothing else going on: nothing asked for
`idle_minutes`, and no slot busy. `judge.auto` lets the dashboard run it inside `judge.hours`.

Things shaped like keys and passwords are masked before anything is written. `export` also masks emails, phone numbers,
addresses, user folders and `scrub_words`. It cannot find every name: treat an export as private, and don't publish
weights trained on it without reading what they were trained on.

    paragon training stats                  # rows per decision, how many judged, how often the small model agreed
    paragon training judge --limit 50       # ask the strong model now (only when idle)
    paragon training export out.jsonl       # the rows with a label from another model; --all, --no-scrub, --since DAYS
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

from . import light, store
from .decide import Response, SystemOneError, noul

DEFAULTS: dict[str, Any] = {
    "enabled": False, "max_state_chars": 40000, "max_mb": 2048, "scrub_words": [],
    "judge": {"auto": False, "hours": [1, 6], "idle_minutes": 20, "per_night": 1500, "max_prompt_chars": 16000,
              "model": None}}
BUSY_MS = 250         # a locked database costs a decision its row, never the turn a wait
PRUNE_EVERY = 500     # rows between looks at the file's size
ENV_DB, ENV_SESSION, ENV_TURN = "JEVH_TRAINING_DB", "JEVH_TRAINING_SESSION", "JEVH_TRAINING_TURN"
SAID_WRONG_Q = ("Does `next_message` tell the assistant that `answer` was wrong, missed something that `request` asked for, "
                "or did not work? A new request or an addition to the work is not that.")

# masked before writing
_SECRETS = [
    (re.compile(r"\b(?:sk|pk|rk|ghp|gho|github_pat|xox[abprs]|glpat|hf|nango)[-_][A-Za-z0-9_\-]{16,}"), "[KEY]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{16,}", re.I), "Bearer [KEY]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "[KEY]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)(\"?\s*[:=]\s*\"?)[^\s,}]{4,}"),
     r"\1\2[KEY]"),
    (re.compile(r"data:[a-z]+/[a-z0-9.+\-]+;base64,[A-Za-z0-9+/=]+"), "[DATA]"),
    (re.compile(r"\b[A-Za-z0-9+/]{800,}={0,2}"), "[DATA]")]
# masked on export, on top of those
_PRIVATE = [
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"(?<![\d.,\-/])(?:\+?1[ .\-]?)?\(?\d{3}\)?[ .\-]\d{3}[ .\-]\d{4}(?![\d\-/])"), "[PHONE]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[ID]"),
    (re.compile(r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:\d{1,4}(?:st|nd|rd|th)?\s+|[A-Z][a-z]*\s+){1,3}"
                r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Ct|Court|Way|Pl|Place|Pkwy|Hwy|Cir|Circle)\b\.?"), "[ADDRESS]"),
    (re.compile(r"(?i)(?<![\w.])([A-Z]:[\\/]+Users[\\/]+|/(?:home|Users)/)[^\\/\s\"']+"), r"\1[USER]"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b(?<!127\.0\.0\.1)"), "[IP]"),
    (re.compile(r"\b[a-z0-9\-]+\.[a-z0-9\-]+\.ts\.net\b", re.I), "[HOST]")]
_CORRECTED = re.compile(
    r"^\W*(?:(?:no|nope|nah)\b(?![- ]+(?:problem|worries|rush|need|thanks))|wrong\b|that'?s (?:not|wrong|incorrect)\b|that isn'?t\b|not (?:what|quite|right)\b|"
    r"you (?:missed|forgot|didn'?t|did not|left out|got (?:it|that) wrong)\b|try again\b|redo\b|(?:it|that|this) "
    r"(?:didn'?t|doesn'?t|did not|does not|still|isn'?t|is not|won'?t)\b|still (?:not|doesn'?t|broken|wrong|the same)\b|"
    r"incorrect\b|this is wrong\b)", re.I)
_WORD = re.compile(r"[a-z0-9]+")


def settings(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Config `training` over the defaults."""
    given = dict((raw or {}).get("training") or {})
    return {**DEFAULTS, **given, "judge": {**DEFAULTS["judge"], **(given.get("judge") or {})}}


def _walk(obj: Any, fn: Callable[[str], str]) -> Any:
    """Apply `fn` to every string in a state or an answer, keys too."""
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, Mapping):
        return {_walk(k, fn) if isinstance(k, str) else k: _walk(v, fn) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_walk(v, fn) for v in obj]
    return obj


def mask_secrets(text: str) -> str:
    for pat, repl in _SECRETS:
        text = pat.sub(repl, text)
    return text


def scrub(text: str, words: list[str] | tuple[str, ...] = ()) -> str:
    """What an export masks: secrets, contact details and `words` (names the patterns can't know). Not everything."""
    text = mask_secrets(text)
    for pat, repl in _PRIVATE:
        text = pat.sub(repl, text)
    for w in words:
        text = re.sub(rf"(?i)\b{re.escape(w)}\b", "[NAME]", text)
    return text


def next_signal(previous: str, message: str) -> str:
    """A quick read of what the user said next: "corrected", "repeated" (much the same request again) or ""."""
    if _CORRECTED.match(message or ""):
        return "corrected"
    a, b = set(_WORD.findall((previous or "").lower())), set(_WORD.findall((message or "").lower()))
    if len(a) >= 4 and len(b) >= 4 and len(a & b) / len(a | b) >= 0.7:
        return "repeated"
    return ""


def top(answer: Mapping[str, Any]) -> str:
    """An answer's pick, to compare two models' answers to one question."""
    kind = str(answer.get("type", ""))
    if kind == "noul":
        return "yes" if float(answer.get("noul") or 0) >= 0.5 else "no"
    if kind == "choice":
        return str(answer.get("choice"))
    probs = answer.get("probabilities") or {}
    return max(probs, key=probs.get) if probs else str(answer.get("score"))


class TrainingLog:
    """The rows, in SQLite (thread-safe; the REPLs write to it from their own processes). A failed write is counted, not
    raised: this never breaks a turn."""

    def __init__(self, path: str | os.PathLike, cfg: Mapping[str, Any] | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self._lock = threading.Lock()
        self._since_prune = 0
        self.dropped = 0
        self.db = store.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute(f"PRAGMA busy_timeout={BUSY_MS}")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS decisions(
              id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, session TEXT, turn INTEGER, persona TEXT, step TEXT, source TEXT,
              model TEXT, state TEXT, questions TEXT, answers TEXT, latency REAL, key TEXT);
            CREATE INDEX IF NOT EXISTS decisions_step ON decisions(step, source);
            CREATE INDEX IF NOT EXISTS decisions_turn ON decisions(session, turn);
            CREATE TABLE IF NOT EXISTS judgements(
              decision INTEGER PRIMARY KEY, ts REAL, model TEXT, answers TEXT, error TEXT, seconds REAL);
            CREATE TABLE IF NOT EXISTS turns(
              session TEXT, turn INTEGER, persona TEXT, started REAL, ended REAL, request TEXT, answer TEXT, stopped TEXT,
              steps INTEGER, next_message TEXT, signal TEXT, said_wrong REAL, said_wrong_model TEXT,
              PRIMARY KEY(session, turn));
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v REAL);""")
        self.db.commit()

    def _write(self, sql: str, args: tuple | list | dict = ()) -> int | None:
        try:
            with self._lock:
                cur = self.db.execute(sql, args)
                self.db.commit()
            return cur.lastrowid
        except sqlite3.Error:
            self.dropped += 1
            return None

    # -- what a turn writes ---------------------------------------------------------------------
    def decision(self, step: str, source: str, state: Any, questions: Mapping[str, Any], resp: Response, session: str = "",
                 turn: int | None = None, persona: str = "") -> int | None:
        try:
            st = json.dumps(_walk(state, mask_secrets), ensure_ascii=False)
            if len(st) > int(self.cfg["max_state_chars"]):
                self.bump("too_big")
                return None
            qs = json.dumps(questions, ensure_ascii=False, sort_keys=True, default=str)
            ans = json.dumps(_walk({k: a.raw for k, a in resp.answers.items()}, mask_secrets), ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            self.dropped += 1
            return None
        rid = self._write(
            "INSERT INTO decisions(ts, session, turn, persona, step, source, model, state, questions, answers, latency, key) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), session, turn, persona, step, source, str(resp.model), st, qs, ans, round(resp.latency_s, 3),
             hashlib.sha1((st + qs).encode("utf-8", "replace")).hexdigest()))
        self.active()
        self._since_prune += 1
        if self._since_prune >= PRUNE_EVERY:
            self._since_prune = 0
            self.prune()
        return rid

    def turn_start(self, session: str, turn: int, message: str) -> None:
        """A new request is also what the user said after the last turn."""
        self.active()
        with self._lock:
            try:
                prev = self.db.execute("SELECT turn, request FROM turns WHERE session=? AND turn<? ORDER BY turn DESC LIMIT 1",
                                       (session, turn)).fetchone()
            except sqlite3.Error:
                prev = None
        text = mask_secrets(str(message))[:4000]
        if prev is not None:
            self._write("UPDATE turns SET next_message=?, signal=? WHERE session=? AND turn=?",
                        (text, next_signal(prev["request"] or "", text), session, prev["turn"]))
        self._write("INSERT OR REPLACE INTO turns(session, turn, started, request) VALUES (?,?,?,?)",
                    (session, turn, time.time(), text))

    def turn_end(self, session: str, turn: int, persona: str, answer: str, stopped: str, steps: int) -> None:
        self.active()
        self._write("UPDATE turns SET persona=?, ended=?, answer=?, stopped=?, steps=? WHERE session=? AND turn=?",
                    (persona, time.time(), mask_secrets(str(answer))[:4000], stopped, steps, session, turn))

    def active(self) -> None:
        """Something is using the models: judging waits (`idle_minutes`)."""
        self._write("INSERT OR REPLACE INTO meta(k, v) VALUES ('last_activity', ?)", (time.time(),))

    def bump(self, key: str) -> None:
        self._write("INSERT INTO meta(k, v) VALUES (?, 1) ON CONFLICT(k) DO UPDATE SET v=v+1", (key,))

    def meta(self, key: str) -> float:
        with self._lock:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return float(r["v"]) if r else 0.0

    def prune(self) -> int:
        """Past `max_mb`, the oldest tenth goes. The file itself doesn't shrink: the room is used again."""
        try:
            with self._lock:
                pages = self.db.execute("PRAGMA page_count").fetchone()[0] - self.db.execute("PRAGMA freelist_count").fetchone()[0]
                size = self.db.execute("PRAGMA page_size").fetchone()[0]
                if pages * size <= float(self.cfg["max_mb"]) * 1024 * 1024:
                    return 0
                n = self.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] // 10 + 1
                cur = self.db.execute("SELECT id FROM decisions ORDER BY id LIMIT 1 OFFSET ?", (n,)).fetchone()
                if cur is None:
                    return 0
                self.db.execute("DELETE FROM judgements WHERE decision<?", (cur["id"],))
                gone = self.db.execute("DELETE FROM decisions WHERE id<?", (cur["id"],)).rowcount
                self.db.commit()
                return gone
        except sqlite3.Error:
            return 0

    # -- what judging reads and writes ----------------------------------------------------------
    def to_judge(self, judge_model: str, limit: int, steps: list[str] | None = None) -> list[dict[str, Any]]:
        """Rows no other model has answered yet, one per distinct question, taking turns between the decisions so the common
        ones don't use up the night: `route` runs every turn, a stall almost never."""
        where = "j.decision IS NULL"
        args: list[Any] = []
        if steps:
            where += f" AND d.step IN ({','.join('?' * len(steps))})"
            args += steps
        with self._lock:
            rows = self.db.execute(
                f"SELECT d.id, d.step, d.source, d.model, d.state, d.questions, d.key FROM decisions d "
                f"LEFT JOIN judgements j ON j.decision=d.id WHERE {where} ORDER BY d.id DESC LIMIT 20000", args).fetchall()
            done = {r["key"] for r in self.db.execute(
                "SELECT d.key FROM judgements j JOIN decisions d ON d.id=j.decision WHERE j.error IS NULL")}
        by_step: dict[str, list[dict[str, Any]]] = {}
        seen = set(done)
        for r in rows:
            if r["key"] in seen or r["model"] == judge_model or r["model"] == f"worker:{judge_model}":
                continue
            seen.add(r["key"])
            by_step.setdefault(r["step"], []).append(dict(r))
        out: list[dict[str, Any]] = []
        queues = list(by_step.values())
        while queues and len(out) < limit:
            for q in list(queues):
                if q and len(out) < limit:
                    out.append(q.pop(0))
                if not q:
                    queues.remove(q)
        return out

    def judged(self, decision: int, model: str, answers: Mapping[str, Any] | None, error: str | None, seconds: float) -> None:
        self._write("INSERT OR REPLACE INTO judgements(decision, ts, model, answers, error, seconds) VALUES (?,?,?,?,?,?)",
                    (decision, time.time(), model, json.dumps(answers, ensure_ascii=False) if answers else None, error,
                     round(seconds, 3)))

    def turns_to_judge(self, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.db.execute(
                "SELECT session, turn, request, answer, next_message FROM turns WHERE said_wrong IS NULL AND "
                "next_message IS NOT NULL AND answer IS NOT NULL ORDER BY started DESC LIMIT ?", (limit,))]

    def said_wrong(self, session: str, turn: int, p: float, model: str) -> None:
        self._write("UPDATE turns SET said_wrong=?, said_wrong_model=? WHERE session=? AND turn=?", (p, model, session, turn))

    # -- what comes out ---------------------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        with self._lock:
            rows = self.db.execute(
                "SELECT d.step, d.source, d.answers, j.answers AS judge, j.error FROM decisions d "
                "LEFT JOIN judgements j ON j.decision=d.id").fetchall()
            turns = self.db.execute(
                "SELECT COUNT(*) AS n, SUM(signal='corrected') AS corrected, SUM(signal='repeated') AS repeated, "
                "SUM(said_wrong>=0.5) AS said_wrong, SUM(said_wrong IS NOT NULL) AS judged FROM turns").fetchone()
        per: dict[str, dict[str, Any]] = {}
        for r in rows:
            s = per.setdefault(r["step"], {"rows": 0, "source": set(), "judged": 0, "unusable": 0, "same": 0, "questions": 0})
            s["rows"] += 1
            s["source"].add(r["source"])
            if r["error"]:
                s["unusable"] += 1
            if r["judge"]:
                s["judged"] += 1
                mine, theirs = json.loads(r["answers"]), json.loads(r["judge"])
                for k in mine:
                    if k in theirs:
                        s["questions"] += 1
                        s["same"] += top(mine[k]) == top(theirs[k])
        return {"per_step": per, "turns": {k: (turns[k] or 0) for k in turns.keys()}, "dropped": self.dropped,
                "too_big": int(self.meta("too_big")), "bytes": self.path.stat().st_size if self.path.exists() else 0}

    def export(self, out: str | os.PathLike, labelled_only: bool = True, private: bool = False, since_days: float | None = None,
               words: list[str] | tuple[str, ...] = (), failures_db: str | os.PathLike | None = None) -> dict[str, int]:
        """One JSON object per line, newest row of each distinct question: `state`, `questions`, `answers` (the label: the judge's,
        else the worker's, else with --all the backend's own), `label` (where it came from), `jev` (what the backend
        said, when the label came from another model), `outcome` (how the turn ended). The shape data/*_labelled.jsonl has."""
        where, args = [], []
        if since_days is not None:
            where.append("d.ts>=?")
            args.append(time.time() - since_days * 86400)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self._lock:
            rows = self.db.execute(
                f"SELECT d.*, j.answers AS judge, j.model AS judge_model FROM decisions d LEFT JOIN judgements j ON j.decision=d.id "
                f"AND j.error IS NULL {clause} ORDER BY d.id DESC", args).fetchall()
            turns = {(r["session"], r["turn"]): dict(r) for r in self.db.execute(
                "SELECT session, turn, stopped, steps, signal, said_wrong FROM turns")}
        failed = _failure_kinds(failures_db)
        clean = (lambda t: t) if private else (lambda t: scrub(t, words))
        seen, n, skipped = set(), 0, 0
        with open(out, "w", encoding="utf-8") as fh:
            for r in rows:
                if r["key"] in seen:
                    continue
                seen.add(r["key"])
                if r["judge"]:
                    label, answers = "judge", json.loads(r["judge"])
                elif r["source"] == "worker":
                    label, answers = "worker", json.loads(r["answers"])
                elif labelled_only:
                    skipped += 1
                    continue
                else:
                    label, answers = "own", json.loads(r["answers"])
                t = turns.get((r["session"], r["turn"])) or {}
                row = {"id": r["id"], "ts": r["ts"], "step": r["step"], "source": r["source"], "model": r["model"], "label": label,
                       "label_model": r["judge_model"] or r["model"], "state": _walk(json.loads(r["state"]), clean),
                       "questions": _walk(json.loads(r["questions"]), clean), "answers": _walk(answers, clean),
                       "outcome": {"stopped": t.get("stopped"), "steps": t.get("steps"), "signal": t.get("signal") or "",
                                   "said_wrong": t.get("said_wrong"),
                                   "failures": failed.get((r["session"], r["turn"]), [])}}
                if label == "judge":
                    row["own"] = _walk(json.loads(r["answers"]), clean)
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                n += 1
        return {"written": n, "no_label": skipped}

    def close(self) -> None:
        with self._lock:
            self.db.close()


def _failure_kinds(path: str | os.PathLike | None) -> dict[tuple, list[str]]:
    """(session, turn) -> what failures.db logged. Read here and not copied: its rows get triaged."""
    if not path or not Path(path).exists():
        return {}
    db = store.connect(path)
    try:
        out: dict[tuple, list[str]] = {}
        for session, turn, kind in db.execute("SELECT session, turn, kind FROM failures"):
            out.setdefault((session, turn), []).append(kind)
        return out
    except sqlite3.Error:
        return {}
    finally:
        db.close()


# -- a tool's Jev call, in the worker's REPL ----------------------------------------------------------
_tool_log: TrainingLog | None = None
_tool_lock = threading.Lock()


def worker_env(log: TrainingLog | None, session: str) -> dict[str, str]:
    """What tells a worker's REPL to keep its tools' decisions (the turn is added as the REPL starts: ENV_TURN)."""
    if log is None:
        return {}
    return {ENV_DB: str(log.path), ENV_SESSION: session}


def note_tool(state: Any, questions: Mapping[str, Any], resp: Response) -> None:
    """decide.SystemOneClient.ask, in a process the harness gave ENV_DB. Named after the first question: tools have no steps."""
    global _tool_log
    try:
        with _tool_lock:
            if _tool_log is None:
                _tool_log = TrainingLog(os.environ[ENV_DB])
        turn = os.environ.get(ENV_TURN, "")
        _tool_log.decision(f"tool:{next(iter(questions), '')}", "tool", state, questions, resp,
                           os.environ.get(ENV_SESSION, ""), int(turn) if turn.isdigit() else None)
    except Exception:  # noqa: BLE001 - a tool must never fail for this
        pass


# -- judging -----------------------------------------------------------------------------------------
def slots_busy(llm) -> bool:
    """Is a one-slot server working? (llama.cpp and Strata answer /slots; anything else says nothing, so no.)"""
    base = str(getattr(llm, "base_url", "") or "").rstrip("/")
    if not base:
        return False
    url = (base[:-3] if base.endswith("/v1") else base) + "/slots"
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return any(s.get("is_processing") for s in json.loads(r.read().decode("utf-8")))
    except (OSError, ValueError, AttributeError):
        return False


def is_idle(log: TrainingLog, llm, idle_minutes: float) -> str:
    """"" when the model is free to judge, else why not."""
    if time.time() - log.meta("last_activity") < idle_minutes * 60:
        return f"the harness was used in the last {idle_minutes:g} minutes"
    if slots_busy(llm):
        return "the model is working"
    return ""


def judge(log: TrainingLog, llm, s: Mapping[str, Any], limit: int, minutes: float = 0, steps: list[str] | None = None,
          idle_minutes: float | None = None, say: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """Ask `llm` what the small model decided, one fresh prompt each, until `limit`, `minutes`, or the harness needs the model.
    A reply that can't be read counts as unusable and isn't asked again; a model that doesn't answer ends the run."""
    j = {**DEFAULTS["judge"], **(s.get("judge") or {})}
    wait = float(j["idle_minutes"] if idle_minutes is None else idle_minutes)
    name = str(getattr(llm, "_model", "") or getattr(llm, "model", "") or "judge")
    done = {"judged": 0, "unusable": 0, "too_big": 0, "turns": 0, "stopped": "", "seconds": 0.0}
    settings_ = {**light.settings({"mode": "light"})}
    end = time.time() + minutes * 60 if minutes else None
    start = time.time()

    def stop_for() -> str:
        if end is not None and time.time() >= end:
            return "out of time"
        return is_idle(log, llm, wait)

    down = 0
    for row in log.to_judge(name, limit, steps):
        why = stop_for()
        if why:
            done["stopped"] = why
            break
        state, questions = json.loads(row["state"]), json.loads(row["questions"])
        if len(light.prompt(state, questions)) > int(j["max_prompt_chars"]):
            log.judged(row["id"], name, None, "too big to ask", 0.0)
            done["too_big"] += 1
            continue
        t0 = time.time()
        try:
            r = light.ask(llm, state, questions, settings_)
        except SystemOneError as e:
            if "could not answer" in str(e):
                down += 1
                if down >= 3:
                    done["stopped"] = f"the model is not answering: {e}"[:200]
                    break
                continue
            log.judged(row["id"], name, None, str(e)[:300], time.time() - t0)
            done["unusable"] += 1
            continue
        down = 0
        log.judged(row["id"], name, {k: a.raw for k, a in r.answers.items()}, None, time.time() - t0)
        done["judged"] += 1
        say(f"  {row['step']}: judged ({time.time() - t0:.1f} s)")
    if not done["stopped"]:
        for t in log.turns_to_judge(limit):
            why = stop_for()
            if why:
                done["stopped"] = why
                break
            state = {"request": t["request"], "answer": t["answer"], "next_message": t["next_message"]}
            try:
                r = light.ask(llm, state, {"wrong": noul(SAID_WRONG_Q)}, settings_)
            except SystemOneError:
                continue
            log.said_wrong(t["session"], t["turn"], r["wrong"].noul, name)
            done["turns"] += 1
    done["seconds"] = round(time.time() - start, 1)
    return done


def judge_llm(cfg):
    """The model that judges: training.judge.model, or the strong model every persona runs on (config models.strong)."""
    from .llm import make_llm
    block = settings(cfg.raw)["judge"].get("model") or (cfg.models or {}).get("strong")
    if not block:
        raise RuntimeError("no model to judge with: set training.judge.model or models.strong")
    return make_llm(block, cfg.providers)


class Nightly:
    """`judge.auto`: inside `judge.hours`, and with nothing else going on, judge what is waiting. Runs in the dashboard."""

    def __init__(self, cfg, every: float = 600.0):
        self.cfg, self.every = cfg, every
        self.s = settings(cfg.raw)
        self.stop = threading.Event()
        self._done_today = 0
        self._day = ""

    def start(self) -> None:
        if self.s["enabled"] and self.s["judge"]["auto"]:
            threading.Thread(target=self._run, name="training-judge", daemon=True).start()

    def _run(self) -> None:
        while not self.stop.wait(self.every):
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - never takes the dashboard down
                print(f"training judge: {type(e).__name__}: {e}", file=sys.stderr)

    def tick(self, now: time.struct_time | None = None) -> dict[str, Any] | None:
        now = now or time.localtime()
        day = time.strftime("%Y-%m-%d", now)
        if day != self._day:
            self._day, self._done_today = day, 0
        first, last = self.s["judge"]["hours"]
        left = int(self.s["judge"]["per_night"]) - self._done_today
        if not first <= now.tm_hour < last or left <= 0:
            return None
        log = TrainingLog(self.cfg.workspace / "training.db", self.s)
        try:
            llm = judge_llm(self.cfg)
            if is_idle(log, llm, float(self.s["judge"]["idle_minutes"])):
                return None
            done = judge(log, llm, self.s, min(left, 100))
            self._done_today += done["judged"] + done["unusable"]
            return done
        finally:
            log.close()


# -- the command -------------------------------------------------------------------------------------
def stat_lines(st: dict[str, Any]) -> list[str]:
    lines = [f"{'decision':28s} {'rows':>6s} {'who':14s} {'judged':>6s} {'unusable':>8s} {'agreed':>7s}"]
    for step, s in sorted(st["per_step"].items(), key=lambda kv: -kv[1]["rows"]):
        same = f"{100 * s['same'] / s['questions']:.0f}%" if s["questions"] else "-"
        lines.append(f"{step[:28]:28s} {s['rows']:6d} {','.join(sorted(s['source']))[:14]:14s} {s['judged']:6d} {s['unusable']:8d} {same:>7s}")
    t = st["turns"]
    lines.append(f"turns {t['n']}: corrected {t['corrected']}, repeated {t['repeated']}; judged {t['judged']}, said wrong {t['said_wrong']}")
    lines.append(f"file {st['bytes'] / 1e6:.1f} MB; too big to keep {st['too_big']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    from .config import load_config
    ap = argparse.ArgumentParser(prog="paragon training", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("stats")
    j = sub.add_parser("judge")
    j.add_argument("--limit", type=int, default=50)
    j.add_argument("--minutes", type=float, default=0)
    j.add_argument("--steps", default="", help="comma separated decisions")
    j.add_argument("--idle-minutes", type=float, default=None, help="how long the harness must have been quiet")
    e = sub.add_parser("export")
    e.add_argument("out")
    e.add_argument("--all", action="store_true", help="also the rows only the backend answered")
    e.add_argument("--no-scrub", action="store_true", help="keep contact details and names in")
    e.add_argument("--since", type=float, default=None, metavar="DAYS")
    a = ap.parse_args(argv)
    cfg = load_config()
    s = settings(cfg.raw)
    path = cfg.workspace / "training.db"
    if not path.exists():
        print(f"nothing kept yet ({path}); training.enabled is {s['enabled']}")
        return 0
    log = TrainingLog(path, s)
    if a.cmd == "judge":
        print(json.dumps(judge(log, judge_llm(cfg), s, a.limit, a.minutes, [x for x in a.steps.split(",") if x] or None,
                               a.idle_minutes, say=print)))
    elif a.cmd == "export":
        got = log.export(a.out, not a.all, a.no_scrub, a.since, tuple(s["scrub_words"]), cfg.workspace / "failures.db")
        print(f"wrote {got['written']} rows to {a.out}; {got['no_label']} have no label from another model yet")
        print("Still private: names and details the patterns can't recognise stay in. Add names to training.scrub_words.")
    else:
        print("\n".join(stat_lines(log.stats())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
