"""Jev trim and no-Jev mode, live (2026-11-17): the Jev calls cut or batched from 89 real turns' worth of training data,
and `jev.mode: none`, measured old against new on the same requests.

Two parts:

  decisions   each case through the decision alone, repeated --reps times, old against new:
    memory    ranking the memory pool: one call per round (old) against every round in one request (new). Same kept
              snippets? Calls and seconds.                                                   [Laya through the adapter]
    mcp       ranking a named MCP server's tools, the same way.                    [Laya, the MCP servers in your config]
    route     who takes a new chat with no Jev: the task's model against Laya, on labelled cases (with a held-out set)
              and, as agreement with Laya, on your own first turns. Seconds a call.             [the worker model + Laya]
    guides    what always sending every tool guide adds to each persona's prompt.                          [no model]
  e2e         full harness turns on the same tasks in three arms:
                old   light Jev, collaborator suggestions and the tool-guide gate on, a call per Choice round
                new   light Jev with this change's defaults
                none  jev.mode: none (the worker's model alone)
              pass rate, seconds, Jev calls, the task model's side calls, model calls and tokens. The cases include
              what already worked (sums, code, a follow-up, routing) as a regression set, and the ones the change
              touches: a memory fact, a skill, the web tool, the browser tool (whose clicks go to the task's model
              with no Jev).

    python evals/bench/jev_trim.py                          # both parts, 3 repeats (about 3 h on Strata)
    python evals/bench/jev_trim.py --part decisions --reps 3
    python evals/bench/jev_trim.py --part e2e --arm new,none --reps 2
    python evals/bench/jev_trim.py --holdout                # the held-out cases only (written apart; don't tune on them)
    python evals/bench/jev_trim.py --offline                # the summary again from the saved results

Needs: the worker model (config models.strong / config.local.yaml; designed for Qwen3.8-Flash-Next on Strata), the Jev
adapter with Laya behind it (openjev/systemone.py + laya_bridge.py; --jev-url), for the mcp part the MCP servers in your
config, and for e2e the web (search) and a browser (the browser tool's Chromium). Your own requests come from
<workspace>/training.db (`training: enabled`); without it only the written cases run. Your requests never go in the
results: a real case is saved as a hash of its session and turn.

What would say the change is wrong:
  memory/mcp  batched rounds keep different snippets or tools from one call per round in more than 1 case in 10 (the same
              questions, so they should agree as often as Laya agrees with itself between repeats), or take as long.
  e2e new     a lower pass rate than old on the regression set, or on the web/browser cases (the tool guides).
  e2e none    a clearly lower pass rate than new on the memory or skill cases, or browser clicks that fail where new
              passes; or more seconds a turn than new (the side calls).
UNVERIFIED until run: every number here is a guess, including that 1 in 10.
Results: jev_trim_raw.json and jev_trim_summary.txt (a live run writes to workspace/evals/<backend>/bench/; see
evals/_out.py), each e2e turn's workspace under runs/jev_trim/<stamp>/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import statistics
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent))
import _out  # noqa: E402  (evals/_out.py: where a run's results go)

RUNS = HERE / "runs" / "jev_trim"
RAW = HERE / "jev_trim_raw.json"
SUMMARY = HERE / "jev_trim_summary.txt"
LIMIT = 10 * 60
D, DEV, FIT, FE, COMFY = "daily_assistant", "high_end_dev", "fitness_coach", "front_end_designer", "comfyui_manager"
OLD = {"collab_suggest": 1, "tool_gate": 1, "batch_rounds": 0}
NEW = {"collab_suggest": 0, "tool_gate": 0, "batch_rounds": 1}
ARMS = {"old": ("light", OLD), "new": ("light", NEW), "none": ("none", NEW)}


# -- the route cases: who should take a new chat -------------------------------------------------------------------
@dataclass
class Route:
    prompt: str
    expect: str
    holdout: bool = False


ROUTES = [
    Route("What's on my calendar tomorrow?", D),
    Route("Remind me to call the plumber on Friday at 9.", D),
    Route("Write a Python script that renames my photos by the date they were taken.", DEV),
    Route("My Flask app throws a 500 on login; here's the traceback: KeyError 'user_id'.", DEV),
    Route("Give me a 3-day beginner gym split.", FIT),
    Route("How much protein should I eat to build muscle at 180 lb?", FIT),
    Route("Pick a color palette and fonts for a bakery website.", FE),
    Route("Make the hero section of my landing page feel more premium.", FE),
    Route("Generate an image of a red fox in the snow at dusk.", COMFY),
    Route("Upscale the last picture you made to 4K.", COMFY),
    # look alike, belong elsewhere (a false positive here is a task sent to the wrong assistant)
    Route("Write the copy for my gym's website homepage.", FE),     # gym, but a website
    Route("Build me a workout tracker app in Python.", DEV),         # workout, but code
    Route("Email my trainer that I'll miss Thursday's session.", D),  # trainer, but an email
    Route("What's a good image size for an Instagram post?", D),     # image, but a question
    # held out: written apart from the ones above
    Route("Book a table for two at an Italian place near me on Saturday.", D, True),
    Route("Refactor this function so it doesn't hit the database in a loop.", DEV, True),
    Route("Plan a 5k training schedule for someone who's never run.", FIT, True),
    Route("Redesign my portfolio site's navigation for mobile.", FE, True),
    Route("Make a short looping video of waves at sunset.", COMFY, True),
    Route("Write a cover photo prompt idea for my bakery's Facebook page.", D, True),   # borderline: words, not a picture
]

# MCP requests that name a server (the server gate keeps it without asking): written ones; real ones join them
MCP_CASES = [
    ("Using davinci-resolve, add a red marker at 10 seconds on the current timeline.", False),
    ("In davinci-resolve, make a new bin called Interviews and move the clips into it.", False),
    ("With davinci-resolve, render the timeline as an H.264 MP4 to my Videos folder.", False),
    ("Use rea to decompile the exe at C:\\tools\\app.exe and list its imports.", False),
    ("Use rea to find the function that checks the license key in this binary.", False),
    ("davinci-resolve: lower the saturation of the second clip a little.", True),
    ("With rea, patch the jump after the version check so it always passes.", True),
]


# -- the e2e cases --------------------------------------------------------------------------------------------------
@dataclass
class Task:
    name: str
    kind: str                 # answer | persona | followup | skill | tool
    prompt: str
    expect: str               # regex on the answer, a persona, a skill name, or a tool name
    group: str                # regression | touched
    before: list[str] = field(default_factory=list)
    memory: list[tuple[str, str, str]] = field(default_factory=list)   # (persona, user, assistant) seeded first
    holdout: bool = False


TASKS = [
    Task("percent", "answer", "What's 17% of 2,340? Just the number.", r"397\.8", "regression"),
    Task("fib", "answer", "Write and run Python that prints the 30th Fibonacci number (fib(1) = fib(2) = 1).",
         r"832,?040", "regression"),
    Task("route-fe", "persona", "Pick a color palette for a bakery website.", FE, "regression"),
    Task("follow-gym", "followup", "make day 2 harder", FIT, "regression", before=["Give me a 3-day beginner gym split."]),
    Task("mem-crew", "answer", "Draft a two-line text to my crew reminding them what time we start tomorrow (a weekday).",
         r"7[:.]15", "touched", memory=[(D, "Our crew starts at 7:15 am on weekdays, 8 on Saturdays.", "Got it.")]),
    Task("skill-workout", "skill", "Write me a 4-week progressive overload plan for back squats, 3 sessions a week.",
         "workout-programming", "touched"),
    Task("web-tool", "answer", "Look up the current population estimate of Denver, Colorado. One number and its source.",
         r"\b\d{3}[,.\s]?\d{3}\b", "touched"),
    Task("browser", "answer", "Open https://example.com in the browser and tell me the main heading on the page.",
         r"Example Domain", "touched"),
    # held out
    Task("h-tax", "answer", "What's 8% sales tax on $1,249.99? Just the amount.", r"100(\.00)?\b", "regression",
         holdout=True),
    Task("h-follow-crew", "followup", "make it friendlier", D, "regression",
         before=["Draft a two-line text telling my crew we start at 8 tomorrow."], holdout=True),
    Task("h-mem-dog", "answer", "Suggest one name for my second dog that sounds good next to my first dog's name. "
         "Say both names.", r"\bMax\b", "touched", memory=[(D, "My dog is named Max, by the way.", "Noted!")],
         holdout=True),
    Task("h-browser", "answer", "Go to https://www.iana.org/help/example-domains in the browser and tell me what the page "
         "says example.com is for, in one sentence.", r"(?i)document|example|illustrat", "touched", holdout=True),
]


# -- helpers --------------------------------------------------------------------------------------------------------
def make_cfg(where: Path, mode: str, limits: dict, jev_url: str, checks: str = "off"):
    from jevh.config import load_config
    cfg = load_config()
    cfg.workspace = where / "ws"
    cfg.personas_dir = where / "personas"
    cfg.personas_dirs = [cfg.personas_dir]
    if not cfg.personas_dir.exists():
        shutil.copytree(ROOT / "personas", cfg.personas_dir, ignore=shutil.ignore_patterns("learned"))
    light = {**(cfg.jev.get("light") or {}), "checks": checks}
    cfg.jev = {**{k: v for k, v in cfg.jev.items() if k not in ("mode", "light")}, "url": jev_url, "mode": mode,
               "light": light}
    cfg.limits = {**cfg.limits, **limits}
    cfg.raw = {**cfg.raw, "jev": cfg.jev, "learning": False, "training": {"enabled": False},
               "failures": {**(cfg.raw.get("failures") or {}), "audit": 0}}
    return cfg


def make_harness(cfg, events: list | None = None):
    from jevh.orchestrator import Harness
    t0 = time.time()
    h = Harness(cfg, on_event=(lambda k, d: events.append((time.time() - t0, k, d))) if events is not None else None)
    h.learning, h.learn_sync, h.tier_mode = False, True, "strong"
    h._ask_user = lambda *a, **k: "Yes, go ahead - your call."
    return h


def strata_free(url: str, wait: float = 1800) -> None:
    """Wait while the model server is busy with someone else's work (never bench on top of Jed's task)."""
    base = url.rstrip("/").removesuffix("/v1")
    end = time.time() + wait
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"{base}/slots", timeout=3) as r:
                slots = json.loads(r.read())
            if not any(s.get("is_processing") for s in slots):
                return
        except (OSError, ValueError):
            return   # (no /slots: not llama.cpp; nothing to wait for)
        print("  (the model server is busy: waiting)", flush=True)
        time.sleep(20)


def rid(session: str, turn: int) -> str:
    return "real-" + hashlib.sha1(f"{session}:{turn}".encode()).hexdigest()[:8]


def real_turns(training: Path, limit: int) -> list[dict]:
    """Your recorded turns (request, persona, first turn or not), newest first. Never written to the results."""
    if not training.is_file():
        return []
    db = sqlite3.connect(f"file:{training}?mode=ro", uri=True)
    rows = db.execute("SELECT session, turn, persona, request FROM turns WHERE request IS NOT NULL AND request != '' "
                      "ORDER BY started DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": rid(s, t), "turn": t, "persona": p, "request": r} for s, t, p, r in rows]


def jev_cost(jev, n0: int) -> tuple[int, float]:
    new = jev.trace[n0:]
    return len(new), round(sum(t.get("latency_s", 0.0) for t in new), 2)


# -- part 1: decisions ----------------------------------------------------------------------------------------------
def part_decisions(a, real: list[dict], where: Path) -> list[dict]:
    from jevh.tiers import shortlist   # noqa: F401  (imported so a broken checkout fails before any model call)
    from jevh.worker import build_system
    from jevh.tools import TOOLS
    rows: list[dict] = []
    cfg = make_cfg(where / "decisions", "light", NEW, a.jev_url)
    src_mem = Path(a.workspace) / "memory"
    if src_mem.is_dir():   # a copy of your memory: the candidates are real, nothing is written to yours
        shutil.copytree(src_mem, cfg.workspace / "memory", dirs_exist_ok=True)
    h = make_harness(cfg)

    # guides: what every tool guide adds to each persona's prompt
    for name, p in h.personas.items():
        if not p.code:
            continue
        lean = build_system(p, [], {}, [], [])
        full = build_system(p, [], {}, [], [t for t in p.tools if t in TOOLS])
        rows.append({"part": "guides", "persona": name, "chars": len(full) - len(lean),
                     "tokens": round((len(full) - len(lean)) / 3.6)})

    # memory: batched rounds against a call per round, on your real requests
    if not a.holdout:
        for rep in range(a.reps):
            for t in real:
                persona = t["persona"] if t["persona"] in h.personas else cfg.default_persona
                cands = h.memory.candidates(persona, cfg.lim("memory_candidates_own"), cfg.lim("memory_candidates_shared"),
                                            t["request"], cfg.lim("memory_search"), cfg.lim("memory_facts"))
                if len(cands) <= 16:
                    continue
                got = {}
                for arm, batch in (("old", 0), ("new", 1)):
                    cfg.limits["batch_rounds"] = batch
                    n0 = len(h.jev.trace)
                    t0 = time.time()
                    try:
                        dec = h.jev.gate_context(t["request"], cands)
                        kept, err = sorted(cands.index(c) for c in dec.kept), None
                    except Exception as e:  # noqa: BLE001 - an error is a result
                        kept, err = None, f"{type(e).__name__}: {e}"
                    calls, secs = jev_cost(h.jev, n0)
                    got[arm] = {"kept": kept, "calls": calls, "jev_seconds": secs, "seconds": round(time.time() - t0, 2),
                                "error": err}
                rows.append({"part": "memory", "case": t["id"], "rep": rep, "candidates": len(cands), **{
                    f"{arm}_{k}": v for arm, g in got.items() for k, v in g.items()},
                    "same": got["old"]["kept"] == got["new"]["kept"]})
                print(f"  memory {t['id']} rep{rep}: same={rows[-1]['same']} calls {got['old']['calls']}->"
                      f"{got['new']['calls']} {got['old']['jev_seconds']}s->{got['new']['jev_seconds']}s", flush=True)

    # mcp: a named server's tools, batched rounds against a call per round
    mcp = {k: t.description for k, t in h.mcp.catalog().items()} if h.mcp else {}
    if mcp:
        about = h.mcp.about()
        servers = set(k.partition(".")[0] for k in mcp)
        cases = [(f"w{i}", q, ho) for i, (q, ho) in enumerate(MCP_CASES)]
        cases += [(t["id"], t["request"], False) for t in real
                  if any(re.search(rf"\b{re.escape(s)}\b", t["request"], re.I) for s in servers)]
        for rep in range(a.reps):
            for cid, q, ho in cases:
                if a.holdout and not ho:
                    continue
                if not any(re.search(rf"\b{re.escape(s)}\b", q, re.I) for s in servers):
                    continue   # (that server is not configured here)
                got = {}
                for arm, batch in (("old", 0), ("new", 1)):
                    cfg.limits["batch_rounds"] = batch
                    n0 = len(h.jev.trace)
                    try:
                        dec, err = h.jev.pick_tools(q, {}, mcp, about), None
                        picks = dec.mcp
                    except Exception as e:  # noqa: BLE001
                        picks, err = None, f"{type(e).__name__}: {e}"
                    calls, secs = jev_cost(h.jev, n0)
                    got[arm] = {"picks": picks, "calls": calls, "jev_seconds": secs, "error": err}
                rows.append({"part": "mcp", "case": cid, "holdout": ho, "rep": rep,
                             **{f"{arm}_{k}": v for arm, g in got.items() for k, v in g.items()},
                             "same": got["old"]["picks"] == got["new"]["picks"]})
                print(f"  mcp {cid} rep{rep}: same={rows[-1]['same']} calls {got['old']['calls']}->{got['new']['calls']}",
                      flush=True)
    else:
        print("  mcp: no MCP servers configured here: skipped", flush=True)
    cfg.limits["batch_rounds"] = 1

    # route: no Jev (the task's model) against Laya, on labelled cases and on your first turns
    hn = make_harness(make_cfg(where / "decisions-none", "none", NEW, a.jev_url))
    first, back = h._persona_shelves()
    route_cases = [(f"r{i}", r.prompt, r.expect, r.holdout) for i, r in enumerate(ROUTES)]
    if not a.holdout:
        route_cases += [(t["id"], t["request"], None, False) for t in real if t["turn"] == 1]
    for rep in range(a.reps):
        for cid, q, expect, ho in route_cases:
            if a.holdout and not ho:
                continue
            got = {}
            for arm, hh in (("laya", h), ("worker", hn)):
                f, b = hh._persona_shelves()
                n0 = len(hh.jev.trace)
                t0 = time.time()
                strata_free(a.model_url) if arm == "worker" else None
                try:
                    d, err = hh.jev.route_tiered(q, f, b, None, ""), None
                    pick = d.persona
                except Exception as e:  # noqa: BLE001
                    pick, err = None, f"{type(e).__name__}: {e}"
                got[arm] = {"pick": pick, "seconds": round(time.time() - t0, 2), "error": err}
            rows.append({"part": "route", "case": cid, "expect": expect, "holdout": ho, "rep": rep,
                         **{f"{arm}_{k}": v for arm, g in got.items() for k, v in g.items()}})
            print(f"  route {cid} rep{rep}: expect={expect} laya={got['laya']['pick']} worker={got['worker']['pick']} "
                  f"({got['worker']['seconds']}s)", flush=True)
    return rows


# -- part 2: e2e ----------------------------------------------------------------------------------------------------
def timed_turn(h, prompt: str):
    watchdog = threading.Timer(LIMIT, h.cancel)
    watchdog.daemon = True
    watchdog.start()
    try:
        return h.turn(prompt), None
    except Exception as e:  # noqa: BLE001 - a crash is a result
        return None, f"{type(e).__name__}: {e}"
    finally:
        watchdog.cancel()


def transcript_text(h) -> str:
    """What the turn's workers wrote and got back (their checkpoints), for checks on what they did."""
    out = []
    for cp in sorted(Path(h.session_dir).glob("*/checkpoint.json")):
        try:
            out.append(json.dumps(json.loads(cp.read_text(encoding="utf-8")).get("messages", [])))
        except (OSError, ValueError):
            pass
    return "\n".join(out)


def run_task(task: Task, arm: str, where: Path, a) -> dict:
    mode, limits = ARMS[arm]
    events: list = []
    h = make_harness(make_cfg(where, mode, limits, a.jev_url), events)
    for persona, user, assistant in task.memory:   # an earlier conversation, in another session
        h.memory.append(persona, user, assistant, "earlier-session")
    personas = []
    strata_free(a.model_url)
    for before in task.before:
        r0, _ = timed_turn(h, before)
        personas.append(r0.persona if r0 else None)
    events.clear()
    n0 = len(h.jev.trace)
    started = time.time()
    r, err = timed_turn(h, task.prompt)
    seconds = round(time.time() - started, 1)
    answer = ((r.answer if r else "") or "").replace("\u202f", " ")
    trace = h.jev.trace[n0:] if r is None else list(r.trace)
    text = transcript_text(h)
    skills = [s for _, k, d in events if k == "skills" for s in getattr(d.get("decision"), "skills", [])]
    read_skills = sorted(set(re.findall(r"ctx\[\\*['\"]skills\\*['\"]\]\[\\*['\"]([\w-]+)", text)))
    persona = r.persona if r else None
    if task.kind == "answer":
        ok = bool(re.search(task.expect, answer))
    elif task.kind == "persona":
        ok = persona == task.expect
    elif task.kind == "followup":
        ok = persona == task.expect and all(p == task.expect for p in personas)
    else:   # skill: Jev loaded it, or (no Jev) the worker read it
        ok = task.expect in skills or task.expect in read_skills
    u = (r.usage if r else {}) or {}
    by_kind = {k[0]: k for k in u.get("by_kind", [])} if isinstance(u.get("by_kind"), list) else u.get("by_kind", {})
    llm = by_kind.get("llm") or {}
    return {"part": "e2e", "case": task.name, "kind": task.kind, "group": task.group, "holdout": task.holdout, "arm": arm,
            "ok": ok, "error": err, "seconds": seconds, "persona": persona, "skills": skills, "read_skills": read_skills,
            "answer": answer[:300],
            "jev_calls": sum(1 for t in trace if not str(t.get("model", "")).startswith("worker:")),
            "side_calls": sum(1 for t in trace if str(t.get("model", "")).startswith("worker:")),
            "side_seconds": round(sum(t.get("latency_s", 0) for t in trace
                                      if str(t.get("model", "")).startswith("worker:")), 1),
            "jev_seconds": round(sum(t.get("latency_s", 0) for t in trace
                                     if not str(t.get("model", "")).startswith("worker:")), 1),
            "llm_calls": llm.get("calls", 0) if isinstance(llm, dict) else 0,
            "input_tokens": llm.get("input", 0) if isinstance(llm, dict) else 0,
            "steps": [s for t in trace for s in [t.get("step")]][:60]}


def part_e2e(a, where: Path) -> list[dict]:
    arms = list(ARMS) if a.arm == "all" else a.arm.split(",")
    keys = [k for k in a.k.split(",") if k]
    tasks = [t for t in TASKS if (t.holdout or not a.holdout) and (not keys or any(k in t.name for k in keys))]
    rows = []
    for rep in range(a.reps):
        for task in tasks:
            for arm in arms:   # interleaved: the arms see the same server load
                row = run_task(task, arm, where / f"{task.name}-{arm}-{rep}", a)
                row["rep"] = rep
                rows.append(row)
                print(f"  {arm:5} {task.name:14} {'ok ' if row['ok'] else 'NO '} {row['seconds']:6.1f}s "
                      f"jev={row['jev_calls']} side={row['side_calls']} llm={row['llm_calls']}"
                      + (f"  ERROR {row['error']}" if row["error"] else ""), flush=True)
                yield row


# -- summary --------------------------------------------------------------------------------------------------------
def pct(n: int, d: int) -> str:
    return f"{n}/{d}" if d else "-"


def mean(xs) -> float:
    xs = [x for x in xs if x is not None]
    return statistics.mean(xs) if xs else 0.0


def summary(rows: list[dict]) -> list[str]:
    L = [f"Jev trim + no-Jev mode, live: {len(rows)} rows", ""]
    g = [r for r in rows if r["part"] == "guides"]
    if g:
        L.append("guides: every tool guide in the prompt adds (chars / ~tokens):  " + ", ".join(
            f"{r['persona']} {r['chars']}/{r['tokens']}" for r in g))
    m = [r for r in rows if r["part"] == "memory"]
    if m:
        ok = [r for r in m if not r["old_error"] and not r["new_error"]]
        L += ["", f"memory ranking ({len({r['case'] for r in m})} real requests x reps, {len(m)} rows):",
              f"  same kept snippets   {pct(sum(r['same'] for r in ok), len(ok))}",
              f"  Jev calls            old {mean(r['old_calls'] for r in ok):.1f}  new {mean(r['new_calls'] for r in ok):.1f}",
              f"  Jev seconds          old {mean(r['old_jev_seconds'] for r in ok):.2f}  "
              f"new {mean(r['new_jev_seconds'] for r in ok):.2f}",
              f"  errors               old {sum(bool(r['old_error']) for r in m)}  new {sum(bool(r['new_error']) for r in m)}"]
        # how often old agrees with itself between repeats: the noise floor for "same"
        by = {}
        for r in ok:
            by.setdefault(r["case"], []).append(r["old_kept"])
        stable = [len({json.dumps(v) for v in vs}) == 1 for vs in by.values() if len(vs) > 1]
        if stable:
            L.append(f"  old agrees with itself across repeats: {pct(sum(stable), len(stable))} requests")
    c = [r for r in rows if r["part"] == "mcp"]
    if c:
        ok = [r for r in c if not r["old_error"] and not r["new_error"]]
        L += ["", f"MCP ranking ({len({r['case'] for r in c})} requests x reps):",
              f"  same picks           {pct(sum(r['same'] for r in ok), len(ok))}"
              f"  (held out {pct(sum(r['same'] for r in ok if r['holdout']), sum(1 for r in ok if r['holdout']))})",
              f"  Jev calls            old {mean(r['old_calls'] for r in ok):.1f}  new {mean(r['new_calls'] for r in ok):.1f}",
              f"  Jev seconds          old {mean(r['old_jev_seconds'] for r in ok):.2f}  "
              f"new {mean(r['new_jev_seconds'] for r in ok):.2f}"]
    rt = [r for r in rows if r["part"] == "route"]
    if rt:
        lab = [r for r in rt if r["expect"]]
        L += ["", "routing a new chat (no Jev: the task's model; light: Laya):"]
        for name, sel in (("labelled", lambda r: not r["holdout"]), ("held out", lambda r: r["holdout"])):
            rs = [r for r in lab if sel(r)]
            L.append(f"  {name:10} Laya {pct(sum(r['laya_pick'] == r['expect'] for r in rs), len(rs))}   "
                     f"task model {pct(sum(r['worker_pick'] == r['expect'] for r in rs), len(rs))}")
        real = [r for r in rt if not r["expect"]]
        if real:
            L.append(f"  your first turns: the task model agrees with Laya on "
                     f"{pct(sum(r['laya_pick'] == r['worker_pick'] for r in real), len(real))}")
        L.append(f"  seconds a call: Laya {mean(r['laya_seconds'] for r in rt):.2f}  "
                 f"task model {mean(r['worker_seconds'] for r in rt):.2f}")
        wrong = [r for r in lab if r["worker_pick"] != r["expect"]]
        for r in wrong:
            L.append(f"    task model wrong: {r['case']} expect {r['expect']} got {r['worker_pick']}"
                     + (f" ERROR {r['worker_error']}" if r["worker_error"] else ""))
    e = [r for r in rows if r["part"] == "e2e"]
    if e:
        arms = [x for x in ARMS if any(r["arm"] == x for r in e)]
        L += ["", f"end to end ({len(e)} turns):", f"{'':24}" + "".join(f"{x:>12}" for x in arms)]
        for label, keep in (("regression set", lambda r: r["group"] == "regression"),
                            ("touched by the change", lambda r: r["group"] == "touched"),
                            ("held out", lambda r: r["holdout"]), ("all", lambda r: True)):
            L.append(f"{label:24}" + "".join(
                f"{pct(sum(r['ok'] for r in e if r['arm'] == x and keep(r)), sum(1 for r in e if r['arm'] == x and keep(r))):>12}"
                for x in arms))
        for label, key in (("seconds a turn", "seconds"), ("Jev calls", "jev_calls"), ("Jev seconds", "jev_seconds"),
                           ("task-model side calls", "side_calls"), ("side-call seconds", "side_seconds"),
                           ("model calls", "llm_calls"), ("input tokens", "input_tokens")):
            L.append(f"{label:24}" + "".join(f"{mean(r[key] for r in e if r['arm'] == x):>12.1f}" for x in arms))
        L.append("per case (passes per arm):")
        for name in dict.fromkeys(r["case"] for r in e):
            L.append(f"  {name:22}" + "".join(
                f"{pct(sum(r['ok'] for r in e if r['arm'] == x and r['case'] == name), sum(1 for r in e if r['arm'] == x and r['case'] == name)):>12}"
                for x in arms))
        L += ["not passed:"]
        for r in e:
            if not r["ok"]:
                got = {"answer": r["answer"][:90], "persona": r["persona"], "followup": r["persona"],
                       "skill": f"loaded {r['skills']} read {r['read_skills']}"}[r["kind"]]
                L.append(f"  {r['arm']:5} {r['case']:14} got {got}" + (f"  ERROR {r['error']}" if r["error"] else ""))
    return L


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--part", default="all", help="decisions, e2e or all")
    ap.add_argument("--arm", default="all", help="e2e arms: old, new, none, or all (comma list)")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--holdout", action="store_true", help="only the held-out cases")
    ap.add_argument("-k", default="", help="e2e: only tasks whose name contains one of these (comma-separated)")
    ap.add_argument("--real", type=int, default=40, help="how many of your recorded turns to use (newest first)")
    ap.add_argument("--jev-url", default="http://127.0.0.1:33001", help="the Jev adapter, with Laya behind it")
    ap.add_argument("--model-url", default="", help="the worker model's server (default: config models.strong's)")
    ap.add_argument("--workspace", default="", help="where your training.db and memory are (default: config workspace)")
    ap.add_argument("--offline", action="store_true")
    _out.add_args(ap)
    a = ap.parse_args()
    out = _out.Out.of(a)
    if a.offline:
        rows = json.loads(out.read(RAW).read_text(encoding="utf-8"))
        print("\n".join(summary(rows)))
        return 0
    from jevh.config import load_config
    cfg = load_config()
    a.workspace = a.workspace or str(cfg.workspace)
    if not a.model_url:
        strong = cfg.models.get("strong") or {}
        a.model_url = str((cfg.providers.get(strong.get("provider")) or {}).get("base_url") or "")
    real = real_turns(Path(a.workspace) / "training.db", a.real)
    print(f"{len(real)} of your recorded turns ({sum(t['turn'] == 1 for t in real)} first turns)", flush=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    where = RUNS / stamp
    path = out.write(RAW)
    rows: list[dict] = []
    if a.part in ("all", "decisions"):
        rows += part_decisions(a, real, where)
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.part in ("all", "e2e"):
        for row in part_e2e(a, where):
            rows.append(row)
            path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = summary(rows)
    out.write(SUMMARY).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nsaved {out.where(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
