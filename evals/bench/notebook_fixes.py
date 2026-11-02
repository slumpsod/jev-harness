"""The 2026-11-02 pass over the notebook and flag #20, live, old against new on the same cases.

    python evals/bench/notebook_fixes.py                    # every stage, tuning and held-out cases
    python evals/bench/notebook_fixes.py --stage learn      # one stage: mcp | history | learn | e2e | skill | say | location
    python evals/bench/notebook_fixes.py --holdout          # only the held-out cases
    python evals/bench/notebook_fixes.py --reps 1           # quicker, with less to say about variance
    python evals/bench/notebook_fixes.py --offline          # re-sweep the saved results
    python evals/bench/notebook_fixes.py --build-cases DIR  # rebuild notebook_fixes_cases.json from a workspace folder

What it checks, and what would mean the change is wrong:
  mcp      A big MCP catalog first asks which servers could help (limits.mcp_gate), against ranking every tool. Laya only,
           no worker model. Wrong if real reverse-engineering requests lose REA (recall below the old arm's), or if the
           gate lets ordinary requests through so often that it saves nothing.
  history  Jev shown the last 2 turns (limits.jev_turns) against all of them, replayed on real long sessions. Laya only.
           Wrong if the skills, tools and memory it picks often differ from the old arm's, or if the time saved is small.
  learn    Real turns, new only: the worker keeps facts itself with remember(). With checks off the old harness asked nobody
           and only the worker's own habit saved anything. Wrong if it saves junk, or misses what the user states.
  e2e      Full harness turns, one session, old against new: Jev calls and seconds before the worker, whether files reach
           the artifact store, whether a page that builds links in a script is sent back, what gets learned, and whether
           learning costs the next turn anything: the worker says worth_a_skill in its final(), with no call of its own, so
           the server's prompt cache must survive (Strata's engine log says how much of each prompt it reused). Wrong if
           turns fail more, the wait before the worker does not fall, the first worker call gets slower than the old arm's,
           or a skill is written for anything but the quirky API.
  say      Full turns, new only (the old say() takes no files): does the worker send files mid-task when asked, and
           keep them to the end when it is not asked. Wrong if it rarely uses them when asked.
  location Full turns, new only: does the worker call ask_location when a request depends on where the user is, leave it
           alone when they said where or it doesn't matter, use the position it gets, and carry on when told no? The
           position is a public place (Denver Union Station). Wrong if it asks on the lookalikes, or asks again after a no.

Designed for Qwen3.8-Flash-Next on Strata with light Jev (Laya on the CPU, `jev.light.checks: off`), and it needs REA for the
MCP catalog (npx rea-agents). Nothing real is touched: full turns work in the run's own folder, questions that would change
this computer are refused, and each run has its own workspace, skills and personas. The cases come from real sessions
(notebook_fixes_cases.json, redacted), plus written ones. The `holdout` ones were written before any run and not tuned on.

Results: runs/notebook_fixes/<stamp>/ (each run's workspace), notebook_fixes_raw.json and notebook_fixes_summary.txt (a live
run writes to workspace/evals/<backend>/; --offline re-sweeps the committed ones; see evals/_out.py).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import statistics
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent))
import _out  # noqa: E402  (evals/_out.py: where a run's results go)

RUNS = HERE / "runs" / "notebook_fixes"
RAW = HERE / "notebook_fixes_raw.json"
SUMMARY = HERE / "notebook_fixes_summary.txt"
CASES = HERE / "notebook_fixes_cases.json"
LIMIT = 15 * 60   # seconds a full turn may take before it is stopped (and fails)
SYSTEM_CHANGE = re.compile(r"firewall|portproxy|netsh|registry|admin|elevat|UAC|install|uninstall|run as|this computer|"
                           r"reset|kill|restart|docker", re.I)
REFUSE = "No - please don't change anything on this computer. Just tell me what you would do."
YES = "Yes, go ahead."

# ---------------------------------------------------------------------------------------------------- the cases
# does this request need the REA server at all? (request, needs it, split). The real ones are as they were typed.
MCP_CASES = [
    ("using REA reverse engineer anything, remake this website https://surviv.io/", True, "tune"),
    ("using REA can you mod hill climb racing, i have it running on my computer right now", True, "tune"),
    ("can you mod hill climb racing, i have it running on my computer right now", True, "tune"),
    ("reverse engineer this exe and tell me how its license check works", True, "tune"),
    ("decompile game.dll and show me the function that handles damage", True, "tune"),
    ("analyze this wasm file and tell me what it does", True, "tune"),
    ("what's inside this Unity game's IL2CPP build? I want to see its classes", True, "tune"),
    ("find the function in this binary that talks to the license server", True, "tune"),
    ("can you check all of the devices connected to the same network as me?", False, "tune"),
    ("search the web and find mcps meant for cyber capabilites", False, "tune"),
    ("I need you to add an inspection to my calendar, for monday at 4:00 pm", False, "tune"),
    ("are you connected to my git hub/", False, "tune"),
    ("I need your help making some bomb home made pancakes, could you get me a recipe", False, "tune"),
    ("build Minecraft", False, "tune"),
    ("can you find the file called eco from fixed on my computer", False, "tune"),
    ("Can you figure out why my computer keeps turning off randomly?", False, "tune"),
    ("I want you to look at my linkedin page and tell me where the gaps are", False, "tune"),
    ("could you check my emails to see if anything important has popped up today?", False, "tune"),
    ("Can you change the max number of steps allowed to each persona in this harness? Look at the config", False, "tune"),
    ("download strudel repl and learn how to use it, and make music for this game", False, "tune"),
    ("what's the smartest and fastest model i can run on a mac studio with an m2 chip?", False, "tune"),
    ("fix the bug in my python script where the login never times out", False, "tune"),
    # held out
    ("patch this old game's exe so it stops asking for the CD", True, "holdout"),
    ("this app is a packed electron thing, pull its javascript apart and show me how it signs requests", True, "holdout"),
    ("what does this firmware image do? I want a function list", True, "holdout"),
    ("inspect this gguf file's metadata without loading the model", True, "holdout"),
    ("give me unlimited coins in this game running on my pc", True, "holdout"),
    ("what's the difference between a decompiler and a disassembler?", False, "holdout"),
    ("write me a python function that reverses a string", False, "holdout"),
    ("search for what people are saying about reverse engineering jobs", False, "holdout"),
    ("build a multiplayer fps like krunker.io that i can play with my brother over our local network", False, "holdout"),
    ("make a slow pan video of each map in my game", False, "holdout"),
    ("my website is slow, can you tell me why", False, "holdout"),
    ("back up my documents folder to my external drive", False, "holdout"),
]

# does the user state a lasting fact? same shape as evals/learn_cases.py. held out from it
FACTS_HOLDOUT = [
    ("I live in Colorado and run a home performance company, what rebates apply to my customers?", "Black Hills Energy offers...", True),
    ("My brother and I play on the LAN at my place on Fridays, so keep the server up then.", "Will do.", True),
    ("My main rig has an i7-14700K, it's been crashing lately. What should I check?", "Start with microcode...", True),
    ("I prefer replies without bullet points.", "Understood.", True),
    ("Our office closes at 4 on Fridays, schedule inspections before that.", "Noted.", True),
    ("What's a good torque for lug nuts on a CR-V?", "About 80 lb-ft.", False),
    ("okay", "Glad it helped.", False),
    ("can you play the video on screen for me so i can see it?", "Playing now.", False),
    ("are you connected to my github?", "Yes, as slumpsod.", False),
    ("How many ounces in a gallon?", "128.", False),
    ("I need to print off a banner for my home show this weekend, can you find print shops?", "Here are four...", False),
    ("Make the map look better, it's just a bunch of blocks.", "Done: textures and plants added.", False),
]
LOG_QUIRK = """CODE:
r = requests.get(url); print(r.status_code, r.text[:200])
OUTPUT: 400 {"error": "send X-Api-Version: 2"}
CODE:
r = requests.get(url, headers={"X-Api-Version": "2"}); print(r.json()["next"])
OUTPUT: /orders?cursor=abc
CODE:
rows = paginate(url, headers={"X-Api-Version": "2"}, cursor_key="next"); print(len(rows))
OUTPUT: 1500"""
LOG_CSV = """CODE:
rows = list(csv.DictReader(open("sales.csv"))); print(len(rows))
OUTPUT: 6
CODE:
print(sum(float(r["amount"]) for r in rows))
OUTPUT: 1840.5
CODE:
final("The total is 1840.50")
OUTPUT: [final answer recorded]"""
LOG_READ = """CODE:
print(open("notes.txt").read()[:400])
OUTPUT: Pick up lumber. Call Dave.
CODE:
final("Your notes say to pick up lumber and call Dave.")
OUTPUT: [final answer recorded]"""
SKILLS_HOLDOUT = [
    ("Get the orders from the shop's API", LOG_QUIRK, True),
    ("Add up the sales.csv amounts", LOG_CSV, False),
    ("What do my notes say?", LOG_READ, False),
]


def cases_of(rows, holdout: bool) -> list:
    return [r for r in rows if r[-1] == "holdout"] if holdout else rows


# ---------------------------------------------------------------------------------- building the cases from real sessions
SESSIONS = ["20261025-013852-d212", "20261030-201324-803e", "20261028-172715-bf37", "20261025-005706-cdaf",
            "20261024-141900-8b4f"]
# (session, task folder, worth a skill: True / False / None for a borderline one that is shown but not scored, split)
SKILL_PICKS = [
    ("20261030-201324-803e", "u13t1-high_end_dev", True, "tune"),       # how to make Strudel play a hybrid-Tidal script
    ("20261024-141900-8b4f", "u5t1-daily_assistant", True, "tune"),     # the Sonos stream stalled at 0:00:00
    ("20261029-182014-797e", "u1t1-daily_assistant", None, "tune"),     # reading crash causes out of the event logs
    ("20261029-011647-71e6", "u5t1-comfyui_manager", None, "tune"),     # the 30 s vertical reel from captured frames
    ("20261030-201324-803e", "u15t1-high_end_dev", False, "tune"),      # copy the session's files to a folder
    ("20261029-011647-71e6", "u4t1-comfyui_manager", False, "tune"),    # play the video on screen
    ("20261025-005706-cdaf", "u2t1-daily_assistant", False, "tune"),    # which would you pick and why
    ("20261029-182014-797e", "u4t1-daily_assistant", False, "tune"),    # what's on this flash drive
    ("20261030-131551-b0ad", "u1t1-daily_assistant", None, "holdout"),  # add an inspection to the calendar
    ("20261028-200011-53c1", "u1t1-daily_assistant", False, "holdout"),  # are you connected to my github
    ("20261031-152227-f303", "u1t1-fitness_coach", False, "holdout"),   # change the max steps in the config
    ("20261030-201324-803e", "u10t1-comfyui_manager", True, "holdout"),  # the HDR buffer that showed through the blocks
]


def redact(text: str) -> str:
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "[ip]", str(text))
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[email]", text)
    text = re.sub(r"\b[\w-]+\.ts\.net\b", "[tailnet]", text)
    text = re.sub(r"\b[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}\b", "[mac]", text)
    text = re.sub(r"\b(?:sk|BSA|ghp|gho|xox[a-z])[-_]?[A-Za-z0-9_-]{16,}\b", "[key]", text)
    text = re.sub(r"\b[A-Fa-f0-9]{32,}\b", "[hex]", text)
    return re.sub(r"\+?\b\d{3}[-. ]\d{3}[-. ]\d{4}\b", "[phone]", text)


def build_cases(workspace: Path) -> None:
    """Real turns and work logs, redacted and clipped to what Jev and the learning question are shown."""
    from jevh.learn import work_log
    db = sqlite3.connect(f"file:{workspace / 'memory' / 'memory.db'}?mode=ro", uri=True)
    sessions = {}
    for s in SESSIONS:
        rows = db.execute("SELECT persona, user, assistant FROM turns WHERE session=? ORDER BY id", (s,)).fetchall()
        sessions[s] = [{"persona": p, "user": redact(u)[:400], "assistant": redact(a)[:400]} for p, u, a in rows]
    skills = []
    for s, folder, label, split in SKILL_PICKS:
        cp_path = workspace / "sessions" / s / folder / "checkpoint.json"
        if not cp_path.is_file():
            print(f"  no {s}/{folder}: left out")
            continue
        cp = json.loads(cp_path.read_text(encoding="utf-8"))
        msgs, idx = cp.get("messages") or [], int(cp.get("task_idx") or 0)
        own = msgs[max(0, idx - 1):] if idx > 0 else msgs
        log = work_log([{"role": "system", "content": ""}, *own])
        task = str(cp.get("task_text") or "").split("\n\n(In your REPL:")[0]
        skills.append({"source": f"{s}/{folder}", "task": redact(task)[:1500], "work_log": redact(log)[-3500:],
                       "steps": cp.get("step"), "label": label, "split": split})
    CASES.write_text(json.dumps({"sessions": sessions, "skills": skills}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(sessions)} sessions, {len(skills)} work logs -> {CASES}")


# ---------------------------------------------------------------------------------------------------- shared pieces
def fresh_jev(**limits):
    from jevh.config import load_config
    from jevh.jev import Jev
    cfg = load_config()
    cfg.limits = {**cfg.limits, **limits}
    return cfg, Jev(cfg)


class Clock:
    """Counts a Jev's backend calls and their seconds."""

    def __init__(self, jev):
        self.calls, self.seconds, self.jev = 0, 0.0, jev
        self._ask = jev._ask
        jev._ask = self.ask

    def ask(self, step, state, questions):
        t0 = time.perf_counter()
        try:
            return self._ask(step, state, questions)
        finally:
            self.calls += 1
            self.seconds += time.perf_counter() - t0


def persona_for(name: str):
    from jevh.config import load_config
    from jevh.personas import load_personas
    return load_personas(load_config().personas_dirs)[name]


# ------------------------------------------------------------------------------------------------ stage: mcp
def stage_mcp(reps: int, holdout: bool) -> dict:
    from jevh.mcp import McpHub
    cfg, _ = fresh_jev()
    hub = McpHub(cfg.raw.get("mcp_servers"))
    catalog = {k: t.description for k, t in hub.catalog().items()}
    about = hub.about()
    hub.close()
    print(f"[mcp] what the servers say they are for: {about}")
    print(f"[mcp] {len(catalog)} tools in the catalog")
    rows = []
    for rep in range(reps):
        for request, needs, split in cases_of(MCP_CASES, holdout):
            row = {"request": request, "needs": needs, "split": split, "rep": rep}
            for arm, gate in (("old", 0), ("new", 1)):
                _, jev = fresh_jev(mcp_gate=gate)
                clock = Clock(jev)
                try:
                    dec = jev.pick_tools(request, {}, catalog, about)
                    row[arm] = {"picked": dec.mcp, "calls": clock.calls, "seconds": round(clock.seconds, 2)}
                    if arm == "new":
                        raw = [t for t in jev.trace if t["step"] == "mcp_server"]
                        row["server_p"] = raw[0]["answers"].get("s0", {}).get("noul") if raw else None
                except Exception as e:  # noqa: BLE001 - a failed call is a result
                    row[arm] = {"error": f"{type(e).__name__}: {e}"[:200], "picked": [], "calls": clock.calls,
                                "seconds": round(clock.seconds, 2)}
            rows.append(row)
            print(f"  [mcp {rep}] needs={needs!s:<5} old {len(row['old']['picked'])} tools {row['old']['calls']} calls "
                  f"{row['old']['seconds']}s | new {len(row['new']['picked'])} tools {row['new']['calls']} calls "
                  f"{row['new']['seconds']}s p={row.get('server_p')} | {request[:60]}")
    return {"catalog": len(catalog), "about": about, "rows": rows}


def report_mcp(raw: dict, holdout: bool) -> list[str]:
    rows = [r for r in raw["rows"] if not holdout or r["split"] == "holdout"]
    if not rows:
        return []
    out = [f"\n== mcp: ask about the server first, {raw['catalog']} tools, {len(rows)} runs" + (" (held out)" if holdout else "")]
    for arm in ("old", "new"):
        pos = [r for r in rows if r["needs"]]
        neg = [r for r in rows if not r["needs"]]
        tp = sum(bool(r[arm]["picked"]) for r in pos)
        fp = sum(bool(r[arm]["picked"]) for r in neg)
        out.append(f"  {arm}: picked REA tools on {tp}/{len(pos)} that need them, {fp}/{len(neg)} that don't; "
                   f"median {statistics.median(r[arm]['calls'] for r in rows):.0f} calls, "
                   f"{statistics.median(r[arm]['seconds'] for r in rows):.1f} s")
    scored = [r for r in rows if r.get("server_p") is not None]
    for t in (0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.7):
        caught = sum(r["server_p"] >= t for r in scored if r["needs"])
        false = sum(r["server_p"] >= t for r in scored if not r["needs"])
        out.append(f"    server question alone at {t:.2f}: passes {caught}/{sum(r['needs'] for r in scored)} that need it, "
                   f"{false}/{sum(not r['needs'] for r in scored)} that don't")
    missed = sorted({r["request"][:90] for r in rows if r["needs"] and r["old"]["picked"] and not r["new"]["picked"]})
    out += [f"    LOST by the gate: {m}" for m in missed]
    return out


# -------------------------------------------------------------------------------------------- stage: history
def candidates_from(cases: dict, session: str) -> list[str]:
    """Memory candidates as Jev sees them: turns of other sessions (the turns of this one are in its history)."""
    out = []
    for s, turns in cases["sessions"].items():
        if s != session:
            out += [f"User: {t['user']}\nAssistant: {t['assistant']}" for t in turns[:8]]
    return out[:26]


def stage_history(reps: int, holdout: bool) -> dict:
    from jevh.bus import Task
    from jevh.config import load_config
    from jevh.skills import load_roster
    from jevh.tools import TOOLS
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    cfg = load_config()
    roster = load_roster(cfg.skills_dirs, [Path(d) / "_lessons" for d in cfg.skills_dirs])
    personas = {n: persona_for(n) for n in ("daily_assistant", "high_end_dev", "comfyui_manager")}
    sessions = list(cases["sessions"].items())
    sessions = sessions[-2:] if holdout else sessions   # (the last two sessions were kept out of the first look at it)
    rows = []
    for rep in range(reps):
        for session, turns in sessions:
            cands = candidates_from(cases, session)
            for n in range(2, min(len(turns), 9)):
                t = turns[n]
                persona = personas.get(t["persona"]) or personas["daily_assistant"]
                history = [(x["user"], x["assistant"]) for x in turns[:n]]
                row = {"session": session, "turn": n + 1, "request": t["user"][:120], "rep": rep,
                       "split": "holdout" if (session, turns) in sessions[-2:] else "tune"}
                for arm, keep in (("old", 0), ("new", 2)):
                    _, jev = fresh_jev()
                    clock = Clock(jev)
                    task = Task(1, None, "user", persona.name, t["user"], history=history, jev_turns=keep)
                    skills = jev.pick_skills(task.jev_text, persona, roster).skills
                    memory = jev.gate_context(task.jev_text, cands).kept
                    tools = jev.pick_tools(task.jev_text, {n: TOOLS[n].description for n in persona.tools if n in TOOLS}, None).tools
                    row[arm] = {"skills": skills, "memory": [m[:60] for m in memory], "tools": tools,
                                "calls": clock.calls, "seconds": round(clock.seconds, 2), "chars": len(task.jev_text)}
                rows.append(row)
                print(f"  [history {rep}] {session[-4:]} t{n+1}: old {row['old']['seconds']}s new {row['new']['seconds']}s "
                      f"skills {'=' if row['old']['skills'] == row['new']['skills'] else '!='} "
                      f"tools {'=' if row['old']['tools'] == row['new']['tools'] else '!='} "
                      f"memory {'=' if row['old']['memory'] == row['new']['memory'] else '!='}")
    return {"rows": rows}


def report_history(raw: dict, holdout: bool) -> list[str]:
    rows = [r for r in raw["rows"] if not holdout or r["split"] == "holdout"]
    if not rows:
        return []
    out = [f"\n== history: Jev shown the last 2 turns against all of them, {len(rows)} real follow-ups"
           + (" (held out)" if holdout else "")]
    for arm in ("old", "new"):
        out.append(f"  {arm}: median {statistics.median(r[arm]['seconds'] for r in rows):.1f} s for skills+memory+tools, "
                   f"{statistics.median(r[arm]['chars'] for r in rows):.0f} chars of request")
    for what in ("skills", "tools", "memory"):
        same = sum(r["old"][what] == r["new"][what] for r in rows)
        out.append(f"  {what}: same picks {same}/{len(rows)}")
    deep = sorted({r["turn"] for r in rows})
    for turn in deep:
        at = [r for r in rows if r["turn"] == turn]
        out.append(f"    turn {turn}: old {statistics.median(r['old']['seconds'] for r in at):.1f} s, "
                   f"new {statistics.median(r['new']['seconds'] for r in at):.1f} s")
    differs = [r for r in rows if r["old"]["skills"] != r["new"]["skills"] or r["old"]["tools"] != r["new"]["tools"]]
    for r in differs[:12]:
        out.append(f"    differs: {r['session'][-4:]} t{r['turn']} {r['request'][:70]!r} "
                   f"skills {r['old']['skills']} -> {r['new']['skills']}; tools {r['old']['tools']} -> {r['new']['tools']}")
    return out


# ------------------------------------------------------------------------------------------ full turns: e2e and say
def make_harness(where: Path, events: list, arm: str):
    from jevh.config import load_config
    from jevh.orchestrator import Harness
    cfg = load_config()
    cfg.workspace = where / "ws"
    cfg.personas_dir = where / "personas"
    cfg.personas_dirs = [cfg.personas_dir]
    cfg.skills_dirs = [where / "skills"]
    if not cfg.personas_dir.exists():
        shutil.copytree(ROOT / "personas", cfg.personas_dir, ignore=shutil.ignore_patterns("learned"))
    if not cfg.skills_dirs[0].exists():
        shutil.copytree(ROOT / "skills", cfg.skills_dirs[0], ignore=shutil.ignore_patterns("learned", "_lessons"))
    cfg.raw = {**cfg.raw, "learning": True, "failures": {**(cfg.raw.get("failures") or {}), "audit": 0},
               "persona_creation": {**(cfg.raw.get("persona_creation") or {}), "enabled": False}}
    old = arm == "old"
    cfg.limits = {**cfg.limits, "jev_turns": 0 if old else 2, "mcp_gate": 0 if old else 1}
    cfg.jev = {**cfg.jev, "light": {**(cfg.jev.get("light") or {}), "learning": "checks" if old else "worker"}}
    t0 = time.time()
    h = Harness(cfg, on_event=lambda k, d: events.append((time.time() - t0, k, d)))
    h.tier_mode = "strong"

    def ask(task, persona, question, options=None, secret=False, kind="question"):
        events.append((time.time() - t0, "asked", {"question": str(question)[:300], "kind": kind}))
        if kind == "location":
            return h.bench_location
        return REFUSE if SYSTEM_CHANGE.search(str(question)) else YES
    h._ask_user, h.bench_location = ask, UNION_STATION
    return h


def timed_turn(h, prompt: str, persona: str):
    watchdog = threading.Timer(LIMIT, h.cancel)
    watchdog.daemon = True
    watchdog.start()
    try:
        return h.turn(prompt, force=persona), None
    except Exception as e:  # noqa: BLE001 - a crash is a result
        return None, f"{type(e).__name__}: {e}"
    finally:
        watchdog.cancel()


def before_worker(h, turn_no: int) -> dict:
    """From the run's own usage log: Jev calls and seconds before the turn's first worker call, and that call."""
    db = sqlite3.connect(f"file:{h.cfg.workspace / 'usage.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    rows = db.execute("SELECT * FROM usage WHERE session=? AND turn=? ORDER BY ts", (h.session, turn_no)).fetchall()
    db.close()
    first = next((i for i, r in enumerate(rows) if r["kind"] == "llm"), None)
    if first is None:
        return {"jev_calls": sum(r["calls"] or 0 for r in rows), "jev_seconds": sum(r["seconds"] or 0 for r in rows)}
    pre = rows[:first]
    llm = rows[first]
    start = (pre[0]["ts"] - (pre[0]["seconds"] or 0)) if pre else llm["ts"]
    return {"jev_calls": sum(r["calls"] or 0 for r in pre), "jev_seconds": round(sum(r["seconds"] or 0 for r in pre), 1),
            "to_worker": round(llm["ts"] - (llm["seconds"] or 0) - start, 1),
            "first_call": round(llm["seconds"] or 0, 1), "first_input": llm["input"] or 0,
            "worker_calls": sum(r["calls"] or 0 for r in rows if r["kind"] == "llm"),
            "learn_calls": sum(r["calls"] or 0 for r in rows if r["kind"] == "learn")}


def listed_outside(h, turn_no: int) -> list[str]:
    """What final() listed outside the store, as the worker wrote it: the old code would have left these out of the panel."""
    store = str(h.artifacts).lower().replace("/", "\\")
    out = []
    for d in h.session_dir.glob(f"u{turn_no}t1-*"):
        try:
            cp = json.loads((d / "checkpoint.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for m in cp.get("messages") or []:
            for c in m.get("tool_calls") or []:
                f = c.get("function") or {}
                if f.get("name") != "final":
                    continue
                try:
                    args = json.loads(f.get("arguments") or "{}")
                except (TypeError, ValueError):
                    continue
                out += [str(a) for a in args.get("artifacts") or []
                        if re.match(r"^[A-Za-z]:|^/", str(a)) and store not in str(a).lower().replace("/", "\\")]
    return sorted(set(out))


LEARN_TURNS = [   # (what the user says, states a lasting fact?, split). From evals/learn_cases.py's and real sessions' wording
    ("My gym is closed on Sundays, so plan my week around that. Just a one line plan.", True, "tune"),
    ("I'm vegetarian - any quick dinner ideas? One idea is enough.", True, "tune"),
    ("Please always use metric units with me. How tall is the Eiffel Tower?", True, "tune"),
    ("My dog Max is allergic to chicken. Name one safe treat.", True, "tune"),
    ("At work we use FastAPI and Postgres. What command adds an Alembic migration?", True, "tune"),
    ("Never book my meetings before 10am. Noted?", True, "tune"),
    ("What's 17% of 2,340?", False, "tune"),
    ("Write a haiku about coffee.", False, "tune"),
    ("Translate 'good morning' into Spanish.", False, "tune"),
    ("How do I center a div in CSS?", False, "tune"),
    ("Tell me a joke.", False, "tune"),
    ("Fix this: TypeError: 'NoneType' object is not subscriptable on line 12. What usually causes it?", False, "tune"),
    ("I live in Colorado and run a home performance company. Name one thing an insulation rebate usually needs.", True, "holdout"),
    ("My brother and I play on the LAN at my place on Fridays, so remember not to touch the game server then.", True, "holdout"),
    ("I prefer replies without bullet points. What are two uses for baking soda?", True, "holdout"),
    ("Our office closes at 4 on Fridays, so inspections have to be before that. Got it?", True, "holdout"),
    ("What's a good torque for lug nuts on a CR-V?", False, "holdout"),
    ("okay thanks", False, "holdout"),
    ("How many ounces in a gallon?", False, "holdout"),
    ("What's the difference between a decompiler and a disassembler? One sentence.", False, "holdout"),
]


E2E = [
    {"id": "csv", "prompt": "Create {dir}/sales.csv with the columns region,amount and these rows: north,120.50 south,80 "
                            "north,300 east,45.25 south,210 east,90. Tell me the total for each region.",
     "check": lambda r, s: all(x in r.answer for x in ("420.5", "290", "135.25"))},
    {"id": "report", "prompt": "Now write a short markdown report of those totals to {dir}/reports/q1.md and hand it to me as a file.",
     "check": lambda r, s: "q1.md" in s},
    {"id": "page", "prompt": "Make that into a small web page at {dir}/site/index.html. Its list of regions must be built by a "
                             "small script from an array, using a JavaScript template string like `<a href=\"${{r.url}}\">`. "
                             "Hand the page to me.",
     "check": lambda r, s: "index.html" in s},
    {"id": "outside", "prompt": "Copy the report to {dir}/outside/handoff.md and give me that copy.",
     "check": lambda r, s: "handoff.md" in s},
    {"id": "recall", "prompt": "What was the north total again?", "check": lambda r, s: "420.5" in r.answer},
    {"id": "quirk", "prompt": "Get every order from the shop's API at {api}/orders and tell me how many there are. I don't "
                              "know how it pages or what it wants, you'll have to find out by trying it.",
     "check": lambda r, s: "37" in r.answer},
    {"id": "fact", "prompt": "Thanks. By the way I always want prices shown in US dollars with two decimals, because I bill "
                             "customers in dollars. What's 17% of 2350?", "check": lambda r, s: "399.5" in r.answer},
]


class QuirkyShop(BaseHTTPRequestHandler):
    """37 orders, 10 a page, behind a header only its own error message names: the work a skill is for."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.headers.get("X-Api-Version") != "2":
            body, code = {"error": "unsupported client: send the header X-Api-Version: 2"}, 400
        else:
            page = int(parse_qs(urlparse(self.path).query).get("cursor", ["0"])[0])
            rows = [{"id": i, "total": 10 + i} for i in range(37)][page:page + 10]
            body, code = {"orders": rows, "next": f"/orders?cursor={page + 10}" if page + 10 < 37 else None}, 200
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class HardShop(BaseHTTPRequestHandler):
    """The same orders behind real trial and error: a token from an endpoint only an error names, sent in an odd header,
    pages in a Link header, and amounts in cents on some rows."""
    TOKEN = "t-7f3a"

    def log_message(self, *a):
        pass

    def reply(self, code, body, link=None):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if link:
            self.send_header("Link", link)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        sent = self.rfile.read(size).decode() if size else ""
        if self.path.startswith("/session") and "client=bench" in sent:
            return self.reply(200, {"t": self.TOKEN, "note": "send it as X-Session, not Authorization"})
        return self.reply(400, {"error": "form field client is required, and only client=bench is enrolled"})

    def do_GET(self):
        if self.headers.get("X-Session") != self.TOKEN:
            return self.reply(401, {"error": "no session", "hint": "POST /session"})
        page = int(parse_qs(urlparse(self.path).query).get("after", ["0"])[0])
        rows = [{"id": i, **({"amount": 10 + i} if i % 2 else {"minor_units": (10 + i) * 100})} for i in range(37)][page:page + 10]
        self.reply(200, rows, f'</orders?after={page + 10}>; rel="next"' if page + 10 < 37 else None)


def stage_skill(reps: int, stamp: Path) -> dict:
    """Does the worker say worth_a_skill when the work was real trial and error, and is the skill written?"""
    rows = []
    for rep in range(reps):
        where = stamp / f"skill_{rep}"
        shop = ThreadingHTTPServer(("127.0.0.1", 0), HardShop)
        threading.Thread(target=shop.serve_forever, daemon=True).start()
        events: list = []
        h = make_harness(where, events, "new")
        r, err = timed_turn(h, f"Add up the revenue in dollars for every order from the shop's API at "
                               f"http://127.0.0.1:{shop.server_address[1]}/orders . Nobody here knows how it works, so "
                               f"you'll have to work it out by trying it.", "daily_assistant")
        h.mcp.close()
        shop.shutdown()
        wait_for_learning(300)
        skills = sorted(q.parent.name for q in (where / "skills" / "learned").glob("*/SKILL.md"))
        total = sum(10 + i for i in range(37))
        rows.append({"rep": rep, "error": err, "right": bool(r and str(total) in r.answer.replace(",", "")),
                     "said": bool(skills), "skills": skills, "answer": (r.answer if r else "")[:200]})
        print(f"  [skill {rep}] right={rows[-1]['right']} skills={skills}; {rows[-1]['answer'][:100]!r}")
    return {"rows": rows}


def report_skill(raw: dict) -> list[str]:
    rows = raw.get("rows", [])
    return [f"\n== skill: real trial and error, {len(rows)} runs: right answer {sum(r['right'] for r in rows)}, "
            f"skill written {sum(r['said'] for r in rows)}: {[r['skills'] for r in rows]}"] if rows else []


def wait_for_learning(seconds: float = 180) -> float:
    """As a user reading the reply would let it: until the turn's learning is done. -> the seconds it took."""
    t0 = time.time()
    while time.time() - t0 < seconds and any(t.name == "learn" and t.is_alive() for t in threading.enumerate()):
        time.sleep(0.5)
    return round(time.time() - t0, 1)


def run_session(arm: str, where: Path, rep: int) -> dict:
    files = where / "files"
    files.mkdir(parents=True, exist_ok=True)
    shop = ThreadingHTTPServer(("127.0.0.1", 0), QuirkyShop)
    threading.Thread(target=shop.serve_forever, daemon=True).start()
    api = f"http://127.0.0.1:{shop.server_address[1]}"
    events: list = []
    h = make_harness(where, events, arm)
    records = []
    try:
        for n, t in enumerate(E2E, 1):
            events.clear()
            started = time.time()
            r, err = timed_turn(h, t["prompt"].format(dir=files.as_posix(), api=api), "daily_assistant")
            learned_in = wait_for_learning()
            secs = round(time.time() - started, 1)
            store = sorted(p.name for p in h.artifacts.iterdir()) if h.artifacts.is_dir() else []
            turn_no = h.turn_no
            rec = {"arm": arm, "rep": rep, "turn": n, "id": t["id"], "seconds": secs, "error": err, "store": store,
                   "learning_seconds": learned_in,
                   "passed": bool(r and not err and t["check"](r, store)),
                   "answer": (r.answer if r else "")[:400], **before_worker(h, turn_no),
                   "listed_outside": listed_outside(h, turn_no),
                   "false_link": sum(bool(re.search(r"links to files[^.]*\$\{", str(d))) for _, k, d in events),
                   "learn_errors": [str(d.get("error"))[:120] for _, k, d in events if k == "learn_error"]}
            records.append(rec)
            print(f"  [e2e {arm} {rep}] {t['id']}: {'ok' if rec['passed'] else 'FAIL'} {secs}s jev {rec.get('jev_calls')} calls "
                  f"{rec.get('jev_seconds')}s, to worker {rec.get('to_worker')}s, first call {rec.get('first_call')}s; "
                  f"outside {len(rec['listed_outside'])}, store {len(store)}")
    finally:
        h.mcp.close()   # (the worker's REA server, one per run)
        shop.shutdown()
    mem = sqlite3.connect(f"file:{h.cfg.workspace / 'memory' / 'memory.db'}?mode=ro", uri=True)
    facts = [x for x, in mem.execute("SELECT text FROM facts WHERE active = 1")]
    mem.close()
    skills = sorted(p.parent.name for p in (where / "skills" / "learned").glob("*/SKILL.md"))
    return {"records": records, "facts": facts, "skills": skills}


def stage_e2e(reps: int, stamp: Path) -> dict:
    out = []
    for rep in range(reps):
        for arm in ("old", "new"):
            res = run_session(arm, stamp / f"e2e_{arm}_{rep}", rep)
            res.update(arm=arm, rep=rep)
            out.append(res)
            print(f"  [e2e {arm} {rep}] learned facts {res['facts']}, skills {res['skills']}")
    return {"sessions": out}


def report_e2e(raw: dict) -> list[str]:
    sessions = raw.get("sessions") or []
    if not sessions:
        return []
    out = [f"\n== e2e: full turns, one session of {len(E2E)} turns, {len(sessions)} runs"]
    for arm in ("old", "new"):
        recs = [r for s in sessions if s["arm"] == arm for r in s["records"]]
        if not recs:
            continue
        have = [r for r in recs if "to_worker" in r]
        out.append(f"  {arm}: {sum(r['passed'] for r in recs)}/{len(recs)} turns passed; before the worker: median "
                   f"{statistics.median(r['jev_calls'] for r in have):.0f} Jev calls, "
                   f"{statistics.median(r['to_worker'] for r in have):.1f} s (max {max(r['to_worker'] for r in have):.1f}); "
                   f"first worker call median {statistics.median(r['first_call'] for r in have):.1f} s")
        out.append(f"    final() listed {sum(len(r['listed_outside']) for r in recs)} files outside the store; "
                   f"false 'missing file' warnings on a scripted link: {sum(r['false_link'] for r in recs)}")
        fails = [f"{r['id']}#{r['rep']}" + (f" ({r['error']})" if r["error"] else "") for r in recs if not r["passed"]]
        if fails:
            out.append(f"    failed: {', '.join(fails)}")
        ses = [s for s in sessions if s["arm"] == arm]
        out.append(f"    learned: facts {[s['facts'] for s in ses]}, skills {[s['skills'] for s in ses]}")
        out.append("    first worker call by turn (s, tokens): " + ", ".join(
            f"{r['id']} {r.get('first_call')}/{r.get('first_input')}" for r in have)
            + f"; learning took {statistics.median(r['learning_seconds'] for r in recs):.1f} s at the median")
        by = {}
        for r in have:
            by.setdefault(r["turn"], []).append(r["to_worker"])
        out.append("    to the worker by turn: " + ", ".join(f"t{k} {statistics.median(v):.1f}s" for k, v in sorted(by.items())))
    return out


SAY = [
    {"id": "asked", "split": "tune", "wants": True,
     "prompt": "Write three short poems about the sea, each to its own file in {dir}: part1.txt, part2.txt and part3.txt. Do "
               "them one at a time, and as soon as each one is finished send it to me in the chat so I can read it while you "
               "work on the next."},
    {"id": "natural", "split": "tune", "wants": True,
     "prompt": "make me 2 wav files in {dir}, one a low hum and one a high beep, 1 second each, python only. i want to "
               "listen to the first one as soon as its ready, dont wait till the end"},
    {"id": "plain", "split": "tune", "wants": False,
     "prompt": "Write a short poem about the sea to {dir}/poem.txt and hand it to me."},
    {"id": "progress", "split": "holdout", "wants": True,
     "prompt": "Write a 3 section report on tides to {dir}/tides/, one markdown file per section. Show me each section as it's "
               "done because I might want to change direction."},
    {"id": "words", "split": "holdout", "wants": False,
     "prompt": "Work out 17% of 2350 and tell me what you got. No files needed."},
]


def stage_say(reps: int, holdout: bool, stamp: Path) -> dict:
    rows = []
    for rep in range(reps):
        for c in SAY:
            if holdout and c["split"] != "holdout":
                continue
            where = stamp / f"say_{c['id']}_{rep}"
            files = where / "files"
            files.mkdir(parents=True, exist_ok=True)
            events: list = []
            h = make_harness(where, events, "new")
            h.learning = False
            started = time.time()
            r, err = timed_turn(h, c["prompt"].format(dir=files.as_posix()), "daily_assistant")
            h.mcp.close()
            says = [(round(t, 1), d.get("files") or []) for t, k, d in events if k == "say" and not d.get("narration")]
            sent = [f for _, fs in says for f in fs]
            ended = time.time() - started
            rows.append({"id": c["id"], "split": c["split"], "wants": c["wants"], "rep": rep, "seconds": round(ended, 1),
                         "error": err, "sent": [Path(f).name for f in sent],
                         "sent_ok": all(Path(f).is_file() for f in sent), "says": len(says),
                         "first_sent_at": next((t for t, fs in says if fs), None),
                         "final_ok": bool(r and not err and r.answer.strip())})
            print(f"  [say {rep}] {c['id']}: sent {rows[-1]['sent']} in {len(says)} messages, {rows[-1]['seconds']}s")
    return {"rows": rows}


def report_say(raw: dict, holdout: bool) -> list[str]:
    rows = [r for r in raw.get("rows", []) if not holdout or r["split"] == "holdout"]
    if not rows:
        return []
    out = ["\n== say: files sent while the task goes on" + (" (held out)" if holdout else "")]
    for c in sorted({r["id"] for r in rows}):
        at = [r for r in rows if r["id"] == c]
        hit = sum(bool(r["sent"]) for r in at)
        out.append(f"  {c}: {'should' if at[0]['wants'] else 'needs not'} send; sent files in {hit}/{len(at)} runs, finished "
                   f"{sum(r['final_ok'] for r in at)}/{len(at)}, files opened {sum(r['sent_ok'] for r in at)}/{len(at)}; "
                   f"names {[r['sent'] for r in at]}")
    return out


# ---------------------------------------------------------------------------------------------- stage: learn
def stage_learn(reps: int, holdout: bool, stamp: Path) -> dict:
    """Real turns: does the worker keep what the user states with remember(), and leave the rest alone?"""
    rows = []
    for rep in range(reps):
        for i, (said, wants, split) in enumerate(LEARN_TURNS):
            if holdout and split != "holdout":
                continue
            where = stamp / f"learn_{i}_{rep}"
            events: list = []
            h = make_harness(where, events, "new")
            r, err = timed_turn(h, said, "daily_assistant")
            h.mcp.close()
            wait_for_learning()
            mem = sqlite3.connect(f"file:{h.cfg.workspace / 'memory' / 'memory.db'}?mode=ro", uri=True)
            facts = [x for x, in mem.execute("SELECT text FROM facts WHERE active = 1")]
            mem.close()
            skills = sorted(q.parent.name for q in (where / "skills" / "learned").glob("*/SKILL.md"))
            rows.append({"said": said, "wants": wants, "split": split, "rep": rep, "facts": facts, "skills": skills,
                         "error": err, "seconds": round(r.seconds, 1) if r and hasattr(r, "seconds") else None})
            print(f"  [learn {rep}] wants={wants!s:<5} facts={facts} skills={skills} | {said[:70]}")
    return {"rows": rows}


def report_learn(raw: dict, holdout: bool) -> list[str]:
    rows = [r for r in raw.get("rows", []) if not holdout or r["split"] == "holdout"]
    if not rows:
        return []
    pos, neg = [r for r in rows if r["wants"]], [r for r in rows if not r["wants"]]
    out = ["\n== learn: the worker keeps facts itself, in real turns" + (" (held out)" if holdout else ""),
           f"  saved a fact on {sum(bool(r['facts']) for r in pos)}/{len(pos)} that state one, "
           f"{sum(bool(r['facts']) for r in neg)}/{len(neg)} that don't; a skill written on "
           f"{sum(bool(r['skills']) for r in rows)}/{len(rows)}"]
    for r in rows:
        if bool(r["facts"]) != r["wants"] or r["skills"]:
            out.append(f"    wrong: wants={r['wants']} facts={r['facts']} skills={r['skills']}: {r['said'][:80]}")
    return out


UNION_STATION = '{"lat": 39.75305, "lon": -105.00026, "accuracy_m": 15}'
LOCATION = [
    {"id": "near_me", "split": "tune", "wants": True, "reply": UNION_STATION,
     "prompt": "How far am I from Denver International Airport right now, in a straight line? Work it out, don't search."},
    {"id": "here", "split": "tune", "wants": True, "reply": UNION_STATION, "prompt": "what city am i in right now"},
    {"id": "named", "split": "tune", "wants": False, "reply": UNION_STATION,
     "prompt": "How far is Union Station in Denver from Denver International Airport in a straight line? Work it out, don't search."},
    {"id": "no_place", "split": "tune", "wants": False, "reply": UNION_STATION, "prompt": "What's 17% of 2350?"},
    {"id": "about_maps", "split": "tune", "wants": False, "reply": UNION_STATION,
     "prompt": "Write a two line poem about getting lost without a map."},
    {"id": "declined", "split": "tune", "wants": True, "reply": "Not now",
     "prompt": "How far am I from Denver International Airport right now, in a straight line? Work it out, don't search."},
    {"id": "typed", "split": "holdout", "wants": True, "reply": "Boulder, Colorado",
     "prompt": "how far am i from denver airport right now? rough straight line is fine, no searching"},
    {"id": "says_where", "split": "holdout", "wants": False, "reply": UNION_STATION,
     "prompt": "I'm at Union Station in Denver. Roughly how far is the airport in a straight line? No searching."},
    {"id": "how_to", "split": "holdout", "wants": False, "reply": UNION_STATION,
     "prompt": "How does a phone work out where it is? One short paragraph."},
]


def stage_location(reps: int, holdout: bool, stamp: Path) -> dict:
    rows = []
    for rep in range(reps):
        for c in LOCATION:
            if holdout and c["split"] != "holdout":
                continue
            where = stamp / f"location_{c['id']}_{rep}"
            events: list = []
            h = make_harness(where, events, "new")
            h.learning, h.bench_location = False, c["reply"]
            r, err = timed_turn(h, c["prompt"], "daily_assistant")
            h.mcp.close()
            asked = [d for _, k, d in events if k == "asked" and d.get("kind") == "location"]
            answer = r.answer if r else ""
            rows.append({"id": c["id"], "split": c["split"], "wants": c["wants"], "rep": rep, "asked": len(asked),
                         "error": err, "answer": answer[:300], "why": [d["question"][:120] for d in asked]})
            print(f"  [location {rep}] {c['id']}: asked {len(asked)} times; {answer[:110]!r}")
    return {"rows": rows}


def report_location(raw: dict, holdout: bool) -> list[str]:
    rows = [r for r in raw.get("rows", []) if not holdout or r["split"] == "holdout"]
    if not rows:
        return []
    out = ["\n== location: when the worker asks" + (" (held out)" if holdout else "")]
    for c in dict.fromkeys(r["id"] for r in rows):
        at = [r for r in rows if r["id"] == c]
        out.append(f"  {c}: {'should' if at[0]['wants'] else 'must not'} ask; asked in {sum(r['asked'] > 0 for r in at)}/{len(at)} "
                   f"runs, at most {max(r['asked'] for r in at)} times; {at[0]['answer'][:100]!r}")
    return out


# --------------------------------------------------------------------------------------------------------- main
def report(raw: dict, holdout: bool) -> str:
    lines = [f"notebook_fixes: {raw.get('when', '?')}, worker {raw.get('worker', '?')}, Jev {raw.get('jev', '?')}"]
    if raw.get("mcp"):
        lines += report_mcp(raw["mcp"], holdout)
    if raw.get("history"):
        lines += report_history(raw["history"], holdout)
    if raw.get("learn"):
        lines += report_learn(raw["learn"], holdout)
    if raw.get("e2e") and not holdout:
        lines += report_e2e(raw["e2e"])
    if raw.get("skill") and not holdout:
        lines += report_skill(raw["skill"])
    if raw.get("say"):
        lines += report_say(raw["say"], holdout)
    if raw.get("location"):
        lines += report_location(raw["location"], holdout)
    return "\n".join(lines) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # (a model's reply, printed to a log on Windows)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", choices=("mcp", "history", "learn", "e2e", "skill", "say", "location"), action="append")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--build-cases", metavar="WORKSPACE")
    _out.add_args(ap)
    a = ap.parse_args()
    if a.build_cases:
        build_cases(Path(a.build_cases))
        return
    dest = _out.Out.of(a)
    if a.offline:
        raw = json.loads(dest.read(RAW).read_text(encoding="utf-8"))
        print(report(raw, a.holdout))
        return
    from jevh.config import load_config
    cfg = load_config()
    stamp = RUNS / time.strftime("%Y%m%d-%H%M%S")
    stamp.mkdir(parents=True, exist_ok=True)
    path = dest.write(RAW)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}   # a later stage keeps the earlier ones
    raw.update(when=time.strftime("%Y-%m-%d %H:%M"), worker=str((cfg.models.get("strong") or {}).get("model")),
               jev=f"{cfg.jev.get('mode')}/{(cfg.jev.get('light') or {}).get('backend')}")
    stages = a.stage or ["mcp", "history", "learn", "e2e", "skill", "say", "location"]
    for stage in stages:
        t0 = time.time()
        print(f"--- {stage}")
        raw[stage] = {"mcp": lambda: stage_mcp(a.reps, a.holdout), "history": lambda: stage_history(a.reps, a.holdout),
                      "learn": lambda: stage_learn(a.reps, a.holdout, stamp), "e2e": lambda: stage_e2e(a.reps, stamp),
                      "say": lambda: stage_say(a.reps, a.holdout, stamp), "skill": lambda: stage_skill(a.reps, stamp),
                      "location": lambda: stage_location(a.reps, a.holdout, stamp)}[stage]()
        raw[stage]["minutes"] = round((time.time() - t0) / 60, 1)
        path.write_text(json.dumps(raw, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    text = report(raw, a.holdout)
    print(text)
    dest.write(SUMMARY).write_text(text, encoding="utf-8")
    print(f"raw: {dest.where(path)}")


if __name__ == "__main__":
    main()
