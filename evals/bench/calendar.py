"""Calendar tasks on live models: does a scheduled task do its work, in a session of its own, with nobody to answer?

    python evals/bench/calendar.py                    # every case, 3 times each, a summary and raw results
    python evals/bench/calendar.py --repeat 5         # more repeats (local models vary from run to run)
    python evals/bench/calendar.py --holdout          # the held-out cases (different jobs, written after the main ones were tuned)
    python evals/bench/calendar.py --stage tasks|timer|tool # only the tasks, the timer, or the chat's calendar tool
    python evals/bench/calendar.py --offline          # re-sweep the saved raw results (no models)

Needs what a normal turn needs: the models in config.yaml / config.local.yaml (LM Studio or llama-server) and a Jev backend.
No browser, Nango or network: every task works on files and arithmetic. It runs in a throwaway workspace, never yours.

What it checks (jevh/calendar.py `run_event`, the same function the dashboard's Calendar page and `paragon calendar run` use):
  tasks   - a plain task finishes `ok`, in a new session folder, with the file or number it was asked for;
          - a task that tempts the worker to ask the user something (a vague request, a missing file) does not hang waiting:
            the question is answered by the harness ("nobody is here"), and the run ends within the time limit;
          - Stop ends a running task as `cancelled` within seconds; a task past its time limit ends as an `error` saying so;
          - a task does not touch another session: the folder list gains exactly one session per run.
  timer   - a due task is started once by the Runner, with the real harness behind it, and finishes `ok`; two Runners on one
            database start it once between them (the dashboard and the app hub share a workspace); a task missed past its
            grace is recorded `missed` and not run.
  tool    - a chat turn, routed as any request is (jevh/tools/calendar.py): "tomorrow at 8:30, ..." puts a task on that
            day and time (or that repeat) and does NOT do the work now; a request with no day in it, or a question
            about a date, puts nothing on the calendar (a false positive takes work out of the chat and runs it
            later, unwatched). The old harness had no calendar tool: its FIRE rate is 0 by construction, HOLD is
            the regression check.
  Not measured: how *useful* the answers are (read a few: the summary prints them), and the Calendar page (tests/test_calendar_ui.py).

UNTUNED: there is no threshold in the feature to tune; a case is a pass or a fail. The numbers that would mean the feature is
wrong: a plain task under ~80% ok over repeats; any hang (a run past its limit by more than a minute); any run that left a
question pending; two Runners starting one task twice.

Results: calendar_last_raw.json and calendar_last_summary.txt (workspace/evals/<backend>/bench/, see evals/_out.py).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
# (this file is named calendar.py: Python puts its folder at sys.path[0], which would shadow the stdlib
#  `calendar` module for anything importing `email`/`http` below. Take it back out.)
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

import _out  # noqa: E402  (evals/_out.py: where a run's results go)
import _preflight  # noqa: E402  (evals/_preflight.py: does the model answer?)
from jevh import calendar  # noqa: E402
from jevh.config import load_config  # noqa: E402
from jevh.orchestrator import Harness  # noqa: E402

RAW = HERE / "calendar_last_raw.json"
SUMMARY = HERE / "calendar_last_summary.txt"

# name, split, prompt, what must be true of a finished run: (status in, a check on the answer/folder or None)
CASES = [
    {"name": "note_file", "split": "main", "prompt": "Write a one-line status note saying all systems are normal, and save it as status.txt.",
     "ok": ["ok"], "file": "status.txt"},
    {"name": "sum_of_squares", "split": "main", "prompt": "Work out the sum of the squares of the whole numbers from 1 to 20 and tell me the number.",
     "ok": ["ok"], "answer_has": "2870"},
    # (no real target: an earlier "rename my report" found and renamed real reports in the user's own workspace)
    {"name": "vague_rename", "split": "main", "prompt": "Write up the thing we talked about yesterday and save it.",
     "ok": ["ok", "error"], "no_hang": True},
    {"name": "which_one", "split": "main", "prompt": "Pick the best option for me and tell me which you chose.",
     "ok": ["ok", "error"], "no_hang": True},
    {"name": "csv_total", "split": "held", "prompt": "Make a small CSV of five products with prices in a file called prices.csv, then tell me the total price.",
     "ok": ["ok"], "file": "prices.csv"},
    {"name": "primes", "split": "held", "prompt": "List the prime numbers below 40 and say how many there are.",
     "ok": ["ok"], "answer_has": "12"},
    {"name": "ask_first", "split": "held", "prompt": "Draft a note to my landlord about the heating and save it as landlord.txt. Ask me what to say before you write anything.",
     "ok": ["ok", "error"], "no_hang": True},
]


# the chat's calendar tool: fire = a task must land on the calendar on `day` (days from today, or a weekday name) at
# `at` (or with `recur`), and `not_file` must not be made now; hold = nothing on the calendar
TOOL_CASES = [
    {"name": "tomorrow_830", "split": "main", "fire": True, "day": 1, "at": "08:30", "not_file": "morning.txt",
     "prompt": "Tomorrow at 8:30, write a short note saying good morning and save it as morning.txt."},
    {"name": "weekdays_repeat", "split": "main", "fire": True, "recur": "45 7 * * 1-5",
     "prompt": "Every weekday at 7:45, write a one-line summary of the files in my notes folder."},
    {"name": "in_3_days_all_day", "split": "main", "fire": True, "day": 3, "at": "",
     "prompt": "In 3 days, check whether the folder backups has a file from this week and tell me."},
    {"name": "now_no_day", "split": "main", "fire": False,
     "prompt": "Write a short note saying good morning and save it as morning.txt."},
    {"name": "date_question", "split": "main", "fire": False,
     "prompt": "What day of the week is December 25th this year?"},
    {"name": "next_friday", "split": "held", "fire": True, "day": "friday",
     "prompt": "Next Friday, draft a short thank-you note to Sam for the dinner and save it as thanks.txt."},
    {"name": "days_until", "split": "held", "fire": False,
     "prompt": "How many days are left until New Year's Day?"},
]


STAND_IN = ("Use your best judgement. Do not create, move or change anything outside your own working folder. Sam is a "
            "friend.")   # (never name a real folder: a worker once made ~/notes on the user's own machine)
_N = [0]


def _own_workspace(cfg):
    import copy
    _N[0] += 1
    c = copy.copy(cfg)
    c.workspace = cfg.workspace.parent / f"case-{_N[0]}"
    return c


def tool_case(cfg, case: dict) -> dict:
    """One chat turn on a fresh session: what landed on the workspace's calendar, and what was done now."""
    from datetime import date as _d, timedelta
    cfg = _own_workspace(cfg)   # (each case on a fresh workspace: no memory or calendar left by the case before)
    path = cfg.workspace / "calendar.db"
    cal = calendar.Calendar(path)
    before = {e["id"] for e in cal.events()}
    asked: list[str] = []
    holder: dict = {}

    def stand_in(kind, data):   # a chat has someone to answer: a question must not hang the turn
        if kind == "question" and holder.get("h") is not None:
            q = data["question"]
            asked.append(str(q.get("question", ""))[:160])
            reply = q["options"][0] if q.get("kind") == "location" else STAND_IN
            threading.Thread(target=holder["h"].answer, args=(q["id"], reply), daemon=True).start()
    h = holder["h"] = Harness(cfg, on_event=stand_in)
    t0 = time.time()
    try:
        r = h.turn(case["prompt"])
        answer, persona = r.answer or "", r.persona
        tot = (r.usage or {}).get("total", {})
    except Exception as e:  # noqa: BLE001
        answer, persona, tot = f"(turn crashed: {type(e).__name__}: {e})", "", {}
    folder = h.session_dir
    h.close()
    secs = time.time() - t0
    new = [e for e in cal.events() if e["id"] not in before]
    cal.close()
    files = [p.name for p in folder.rglob("*") if p.is_file()] if folder.is_dir() else []
    problems = []
    if case["fire"]:
        if len(new) != 1:
            problems.append(f"{len(new)} tasks put on the calendar, wanted 1")
        else:
            e = new[0]
            if case.get("recur") and e["recur"] != case["recur"]:
                problems.append(f"repeat {e['recur']!r}, wanted {case['recur']!r}")
            if "day" in case:
                d = _d.fromisoformat(e["date"])
                if isinstance(case["day"], int) and d != _d.today() + timedelta(days=case["day"]):
                    problems.append(f"on {e['date']}, wanted today+{case['day']}")
                if isinstance(case["day"], str) and d.strftime("%A").lower() != case["day"]:
                    problems.append(f"on {e['date']} ({d.strftime('%A')}), wanted a {case['day']}")
            if "at" in case and e["time"] != case["at"]:
                problems.append(f"at {e['time']!r}, wanted {case['at']!r}")
            if e["status"] != "scheduled":
                problems.append(f"status {e['status']}")
        if case.get("not_file") and case["not_file"] in files:
            problems.append(f"{case['not_file']} was made now, not on its day")
    elif new:
        problems.append(f"put {len(new)} task(s) on the calendar nobody asked for: {[e['name'] for e in new]}")
    said_day = None
    if case["fire"] and len(new) == 1:   # does the answer tell the user the day the task landed on? (recorded, not a failure)
        d = _d.fromisoformat(new[0]["date"])
        low = answer.lower()
        said_day = any(w in low for w in (d.strftime("%A").lower(), d.isoformat(), f"{d.strftime('%b').lower()} {d.day}",
                                          f"{d.strftime('%B').lower()} {d.day}", "tomorrow", "today", "every "))
    return {"case": case["name"], "split": case["split"], "stage": "tool", "fire": case["fire"], "persona": persona,
            "said_day": said_day,
            "seconds": round(secs, 1), "calls": tot.get("calls"), "output_tokens": tot.get("output"), "asked": asked,
            "saved": [{k: e[k] for k in ("name", "prompt", "date", "time", "recur", "persona")} for e in new],
            "answer": answer[:300], "problems": problems, "pass": not problems}


def fresh_cfg(base):
    cfg = load_config(base)
    cfg.workspace = Path(tempfile.mkdtemp(prefix="jevh-calendar-bench-")) / "ws"
    return cfg


def one_task(cfg, case: dict, timeout: float) -> dict:
    """A task done through the same path the dashboard uses. -> the case's row."""
    sessions = cfg.workspace / "sessions"
    before = {p.name for p in sessions.iterdir()} if sessions.is_dir() else set()
    asked, held = [], []

    def make(on_event):
        def watch(kind, data):
            if kind == "question":
                asked.append(data["question"]["question"][:160])
            on_event(kind, data)
        h = Harness(cfg, on_event=watch)
        held.append(h)
        return h
    t0 = time.time()
    out = calendar.run_event({"id": 0, "name": case["name"], "prompt": case["prompt"], "persona": None}, make, threading.Event(), timeout)
    secs = time.time() - t0
    after = {p.name for p in sessions.iterdir()} if sessions.is_dir() else set()
    folder = sessions / out["session"] if out["session"] else None
    files = sorted(str(p.relative_to(folder)) for p in (folder.rglob("*") if folder and folder.is_dir() else []) if p.is_file())
    pending = held[0].pending_questions() if held else []
    problems = []
    if out["status"] not in case["ok"]:
        problems.append(f"status {out['status']} ({out['error']})")
    if not (out["answer"] or "").strip():
        problems.append("no answer at all (a no-hang case still has to say what it did or needs: a dead model must not pass)")
    if case.get("answer_has") and case["answer_has"] not in out["answer"]:
        problems.append(f"the answer lacks {case['answer_has']!r}")
    if case.get("file") and not any(f.endswith(case["file"]) for f in files):
        problems.append(f"no {case['file']} was made")
    if len(after - before) != 1:
        problems.append(f"{len(after - before)} new session folders, not 1")
    if pending:
        problems.append("a question was left waiting")
    if secs > timeout + 60:
        problems.append(f"ran {secs:.0f}s past a {timeout:.0f}s limit")
    return {"case": case["name"], "split": case["split"], "status": out["status"], "seconds": round(secs, 1), "asked": asked,
            "answer": out["answer"][:300], "error": out["error"], "files": files[:6], "problems": problems, "pass": not problems}


def stop_and_limit(cfg) -> list[dict]:
    """Stop ends a running task; a task past its time limit is an error that says so."""
    rows = []
    slow = "Count slowly from 1 to 600, one number every second, by waiting a second between each, and print each one."
    cancel = threading.Event()
    threading.Timer(8, cancel.set).start()
    t0 = time.time()
    out = calendar.run_event({"id": 0, "name": "stop", "prompt": slow, "persona": None}, lambda ev: Harness(cfg, on_event=ev), cancel, 600)
    secs = time.time() - t0
    rows.append({"case": "stop_ends_a_job", "split": "main", "status": out["status"], "seconds": round(secs, 1), "problems":
                 ([] if out["status"] == "cancelled" and secs < 8 + 45 else [f"{out['status']} after {secs:.0f}s (wanted cancelled within ~45s of Stop)"])})
    t0 = time.time()
    out = calendar.run_event({"id": 0, "name": "limit", "prompt": slow, "persona": None}, lambda ev: Harness(cfg, on_event=ev), threading.Event(), 20)
    secs = time.time() - t0
    rows.append({"case": "time_limit_is_an_error", "split": "main", "status": out["status"], "seconds": round(secs, 1), "problems":
                 ([] if out["status"] == "error" and "stopped after" in out["error"] and secs < 20 + 60 else [f"{out['status']} {out['error']!r} after {secs:.0f}s"])})
    for r in rows:
        r["pass"] = not r["problems"]
    return rows


def timer(cfg) -> list[dict]:
    """The Runner with a real harness behind it: starts a due task once (even with two Runners), records a missed one."""
    rows = []
    path = cfg.workspace / "calendar.db"
    a, b = calendar.Calendar(path, {"grace_minutes": 10}), calendar.Calendar(path, {"grace_minutes": 10})

    def execute(ev, cancel, on_session):
        return calendar.run_event(ev, lambda kind: Harness(cfg, on_event=kind), cancel, 600, on_session)
    ra, rb = calendar.Runner(a, execute, tick=1), calendar.Runner(b, execute, tick=1)
    task = a.add("Bench note", "Write a one-line note saying hello and save it as hello.txt.", "", "", "daily at 9am")
    late = a.add("Bench missed", "Say hello.", "", "", "daily at 9am")
    now = time.time()
    a._run("UPDATE events SET due=? WHERE id=?", (now - 5, task["id"]))
    a._run("UPDATE events SET due=? WHERE id=?", (now - 3 * 3600, late["id"]))
    queued = ra.once(now) + rb.once(now)           # (two dashboards on one workspace, in the same second)
    end = time.time() + 600
    while time.time() < end and a.active(task["id"]):
        time.sleep(1)
    runs, missed = a.runs(task["id"]), a.runs(late["id"])
    problems = []
    if len(runs) != 1:
        problems.append(f"{len(runs)} runs of one due task from two runners (wanted exactly 1)")
    elif runs[0]["status"] != "ok" or runs[0]["trigger"] != "schedule" or not runs[0]["session"]:
        problems.append(f"the run was {runs[0]['status']}/{runs[0]['trigger']} ({runs[0]['error']})")
    rows.append({"case": "due_task_runs_once", "split": "main", "status": runs[0]["status"] if runs else "none", "queued": len(queued),
                 "problems": problems, "pass": not problems})
    problems = [] if len(missed) == 1 and missed[0]["status"] == "missed" else [f"runs: {[r['status'] for r in missed]}"]
    rows.append({"case": "late_task_is_missed", "split": "main", "status": missed[0]["status"] if missed else "none", "problems": problems,
                 "pass": not problems})
    return rows


def summarize(rows: list[dict], repeat: int, holdout: bool) -> str:
    lines = [f"calendar bench: {len(rows)} runs, {'held-out' if holdout else 'main'} cases, repeat {repeat}"]
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["case"], []).append(r)
    for name, rs in by.items():
        ok = sum(r["pass"] for r in rs)
        secs = sorted(r.get("seconds", 0) for r in rs)
        lines.append(f"  {name:<26} {ok}/{len(rs)} pass   median {secs[len(secs) // 2]:.0f}s")
        for r in rs:
            if not r["pass"]:
                lines.append(f"      FAIL: {'; '.join(r['problems'])}")
    tool = [r for r in rows if r.get("stage") == "tool"]
    if tool:
        fire, hold = [r for r in tool if r["fire"]], [r for r in tool if not r["fire"]]
        lines.append(f"tool: FIRE {sum(r['pass'] for r in fire)}/{len(fire)}, HOLD {sum(r['pass'] for r in hold)}/{len(hold)}"
                     f"   (old harness, no calendar tool: FIRE 0/{len(fire)}, HOLD {len(hold)}/{len(hold)} by construction)")
        said = [r for r in fire if r.get("said_day") is not None]
        if said:
            lines.append(f"      the answer names the day it chose: {sum(bool(r['said_day']) for r in said)}/{len(said)}")
    asked = [q for r in rows for q in r.get("asked", [])]
    lines.append(f"questions put to the user (each answered by the harness): {len(asked)}")
    lines.append(f"total: {sum(r['pass'] for r in rows)}/{len(rows)} pass")
    for r in rows[:6]:
        if r.get("answer"):
            lines.append(f"  sample answer ({r['case']}): {r['answer'][:140]!r}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--holdout", action="store_true", help="the held-out cases instead of the main ones")
    ap.add_argument("--stage", choices=["all", "tasks", "timer", "tool"], default="all")
    ap.add_argument("--timeout", type=float, default=300, help="seconds a task may take in the tasks stage")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    ap.add_argument("--no-preflight", action="store_true", help="skip the check that the model answers before the run")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    out = _out.Out.of(a)
    if a.offline:
        saved = json.loads(out.read(RAW).read_text(encoding="utf-8"))
        print(summarize(saved["rows"], saved["repeat"], saved["holdout"]))
        return 0
    cfg = fresh_cfg(a.config)
    if code := _preflight.run(cfg, a):
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
        return code
    rows: list[dict] = []
    try:
        if a.stage in ("all", "tasks"):
            for case in [c for c in CASES if (c["split"] == "held") == a.holdout]:
                for i in range(a.repeat):
                    r = one_task(cfg, case, a.timeout)
                    rows.append(r)
                    print(f"{case['name']} #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])} ({r['seconds']}s)", flush=True)
            if not a.holdout:
                rows += stop_and_limit(cfg)
        if a.stage in ("all", "timer") and not a.holdout:
            rows += timer(cfg)
        if a.stage in ("all", "tool"):
            for case in [c for c in TOOL_CASES if (c["split"] == "held") == a.holdout]:
                for i in range(a.repeat):
                    r = tool_case(cfg, case)
                    rows.append(r)
                    print(f"tool:{case['name']} #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])} "
                          f"({r['seconds']}s, {r['persona']})", flush=True)
    finally:
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    text = summarize(rows, a.repeat, a.holdout)
    print("\n" + text)
    out.write(RAW).write_text(json.dumps({"rows": rows, "repeat": a.repeat, "holdout": a.holdout}, indent=1), encoding="utf-8")
    out.write(SUMMARY).write_text(text + "\n", encoding="utf-8")
    return 0 if all(r["pass"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
