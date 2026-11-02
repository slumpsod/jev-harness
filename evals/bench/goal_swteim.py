"""/goal (S.W.T.E.I.M., Start With The End In Mind), live: does a long task go better when the worker first describes the
finished product as checkable behaviour, asks about what is unclear, and works backwards from it, than when it gets the
request as it is? jevh/goal.py.

    python evals/bench/goal_swteim.py                    # dev + regression tasks, both arms, 1 repeat
    python evals/bench/goal_swteim.py --holdout          # the held-out tasks (written before any run, not tuned on)
    python evals/bench/goal_swteim.py --tasks svg_landscape,3d_still --reps 2
    python evals/bench/goal_swteim.py --all --reps 2     # every task
    python evals/bench/goal_swteim.py --dry              # the plan; nothing runs
    python evals/bench/goal_swteim.py --report           # summarize this machine's saved rows again, no model
    python evals/bench/goal_swteim.py --offline          # the same for the committed raw rows

Arms on the same tasks through the harness's own code (Harness.turn on high_end_dev, the configured worker model and
Jev): `base` sends the request as it is, `goal` sends "/goal <request>" with the method as first written (goal.method v1),
`goal2` the same with v2 (a rough whole version first, kept saved; written after v1's first SVG run measured the picture
for 36 steps and timed out with nothing). All get 200 steps (a normal turn has the persona's 80; /goal raises it to
goal.max_steps), so the method is the only difference. Designed for Qwen3.8-Flash-Next
on Strata with light Jev (Laya); any configured worker works. Needs Playwright's Chromium (the visual tasks are rendered
and scored with it; the worker can use it too) and, for the 3D tasks, internet access for three.js from a CDN.

Tasks (evals/bench/goal_tasks.py):
  rulebook1 / rulebook11 (held out)   18 policy pages -> policy.py, 80 hidden cases (evals/bench/long_tasks.py)
  expenses                            a CLI expense tracker; 10 hidden tests of what the request states, 7 of what only
                                      the user's notes say (asking is how a worker learns those)
  svg_landscape / svg_badge (held out)  a picture to redraw as SVG
  3d_still / 3d_stack (held out)        a ray-traced picture to rebuild as a WebGL scene
  roman (regression)                  a small, fully stated task: what /goal costs where it is not needed

A worker's questions (ask_user) go to a simulated user: the worker model, thinking off, answering in a few sentences
from the task's private notes (goal_tasks.*_NOTES), "your call" for anything they do not cover, and never to change
this computer outside the task folder. Every question and answer is saved with the run.

Per run: graded result (hidden tests passed / visual score 0..1), minutes, steps, model calls, tokens, questions asked
(and at which step), whether GOAL.md was written and how many checklist items it ticked, gate bounces, time-outs.
Results: runs/goal_swteim/rows.jsonl (resumable: a finished (task, arm, rep) is not re-run), each run's folder under
runs/goal_swteim/ws/, side-by-side pictures of the visual tasks under runs/goal_swteim/compare/, and goal_swteim_raw.json +
goal_swteim_summary.txt in workspace/evals/<backend>/bench/ (--out DIR; --save-committed replaces the committed ones
beside this file: see evals/_out.py). Local models vary from run to run: one repeat says little about one task.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import _out  # noqa: E402  (evals/_out.py: where a run's results go)
import goal_tasks  # noqa: E402

RUNS = HERE / "runs" / "goal_swteim"
ROWS = RUNS / "rows.jsonl"
RAW = HERE / "goal_swteim_raw.json"
SUMMARY = HERE / "goal_swteim_summary.txt"
PERSONA = "high_end_dev"
STEPS = 200
ARMS = ("base", "goal", "goal2", "goal3")
METHOD = {"goal": "v1", "goal2": "v2", "goal3": "v2"}   # /goal arms: the wording each sends (jevh/goal.py METHODS)
REMIND = {"goal3"}   # ...and the arms the harness reminds (goal.remind: GOAL.md, then the deliverable)

USER_SYSTEM = ("You are the user who asked an AI assistant for the task below. The assistant is asking you something while "
               "it works. Reply as that user would: briefly and plainly, a few sentences at most, from your private notes. "
               "If your notes do not cover a question, say it is the assistant's call. Answer only what is asked; do not "
               "recite your notes. Never write code or do the work yourself. Installing a Python package with pip is fine; "
               "refuse anything else that would change this computer outside the project folder.")
USER_ASK = ("Your request was:\n{prompt}\n\nYour private notes:\n{notes}\n\nThe assistant asks:\n{question}\n{options}"
            "\nYour reply:")


# ------------------------------------------------------------------------------------------------ the harness
class SimUser:
    """Answers a worker's ask_user() from the task's notes, with the worker model (thinking off)."""

    def __init__(self, cfg):
        from jevh.llm import make_llm, with_thinking
        block = with_thinking(dict(cfg.models["strong"]), "none", cfg.providers)
        self.llm = make_llm({**block, "max_tokens": 600}, cfg.providers)

    def answer(self, task: dict, question: str, options) -> str:
        opts = f"Options offered: {options}\n" if options else ""
        try:
            r = self.llm.chat([{"role": "system", "content": USER_SYSTEM},
                               {"role": "user", "content": USER_ASK.format(prompt=task["prompt"], notes=task["notes"],
                                                                           question=str(question)[:4000], options=opts)}])
            text = re.sub(r"<think>.*?</think>", "", r.text or "", flags=re.S).strip()
        except Exception as e:  # noqa: BLE001 - the run goes on with a neutral answer
            text = f"(simulated user failed: {type(e).__name__})"
        return text or "Your call - use your judgement."


def make_harness(ws: Path, events: list, task: dict, sim: SimUser, asks: list, arm: str = "goal"):
    from jevh.config import load_config
    from jevh.orchestrator import Harness
    cfg = load_config()
    cfg.workspace = ws / "harness"
    cfg.personas_dir = ws / "personas"
    cfg.personas_dirs = [cfg.personas_dir]
    shutil.copytree(ROOT / "personas", cfg.personas_dir, ignore=shutil.ignore_patterns("learned"), dirs_exist_ok=True)
    cfg.raw = {**cfg.raw, "learning": False, "failures": {**(cfg.raw.get("failures") or {}), "audit": 0},
               "goal": {"max_steps": STEPS, "clarify": True, "method": METHOD.get(arm, "v1"), "remind": arm in REMIND},
               "persona_creation": {**(cfg.raw.get("persona_creation") or {}), "enabled": False}}
    t0 = time.time()
    h = Harness(cfg, on_event=lambda k, d: events.append((time.time() - t0, k, d)))
    h.learning, h.tier_mode = False, "strong"
    p = h.personas[PERSONA]
    p.tools, p.can_request, p.max_steps = list(task["tools"]), [], STEPS   # both arms: 200 steps
    if hasattr(p, "mcp"):
        p.mcp = []

    def ask(task_, persona, question, options=None, secret=False):
        step = max([d.get("step", 0) for _, k, d in events if k == "code"] or [0])
        a = sim.answer(task, question, options)
        asks.append({"t": round(time.time() - t0, 1), "step": step, "question": str(question)[:3000],
                     "options": options, "answer": a})
        events.append((time.time() - t0, "asked", {"question": str(question)[:500]}))
        return a
    h._ask_user = ask
    return h, cfg


def goal_md(ws: Path) -> dict:
    """The GOAL.md the worker wrote (its own folder or the task folder): size, checklist items, ticked."""
    found = sorted(list(ws.glob("harness/sessions/*/*/GOAL.md")) + list(ws.glob("task/GOAL.md")),
                   key=lambda p: p.stat().st_mtime)
    if not found:
        return {"goal_md": False}
    text = found[-1].read_text(encoding="utf-8", errors="replace")
    # a checklist is "- [ ]" / "- [x]" lines, or a table whose last cell is the step's status (seen live: "| ... | done |")
    status = r"done|todo|to do|pending|in progress|not started|open|yes|no|passed|failed|✅|✔|☐|⬜|❌"
    items = len(re.findall(r"^\s*(?:[-*]|\d+\.) \[[ xX✓]\]", text, re.M)) + \
        len(re.findall(rf"^\|.*\|\s*(?:{status})\b[^|]*\|\s*$", text, re.M | re.I))
    ticked = len(re.findall(r"^\s*(?:[-*]|\d+\.) \[[xX✓]\]", text, re.M)) + \
        len(re.findall(r"^\|.*\|\s*(?:done|yes|passed|✅|✔)\b[^|]*\|\s*$", text, re.M | re.I))
    return {"goal_md": True, "goal_md_chars": len(text), "goal_items": items, "goal_ticked": ticked,
            "goal_md_head": text[:1500]}


def reminders(ws: Path) -> dict:
    """The harness's /goal reminders in the saved conversation (goal3): which ones, and at which step."""
    out = {"reminded_goal": [], "reminded_deliver": []}
    for cp in ws.glob("harness/sessions/*/u1t1-*/checkpoint.json"):
        try:
            msgs = json.loads(cp.read_text(encoding="utf-8")).get("messages", [])
        except (OSError, ValueError):
            continue
        step = 0
        for m in msgs:
            if m.get("role") == "assistant":
                step += 1
            text = str(m.get("content") or "")
            if "Harness note (/goal)" in text:
                out["reminded_goal" if "no GOAL.md" in text else "reminded_deliver"].append(step)
    return out


def _rev() -> str:
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def run_one(name: str, arm: str, rep: int, sim_holder: dict, scale: float) -> dict:
    ws = RUNS / "ws" / f"{name}__{arm}__r{rep}"
    if ws.exists():
        shutil.rmtree(ws, ignore_errors=True)
    folder = ws / "task"
    task = goal_tasks.make(name, folder)
    events: list = []
    asks: list = []
    row = {"task": name, "kind": task["kind"], "arm": arm, "rep": rep, "holdout": task["holdout"],
           "regression": task["regression"], "rev": _rev()}
    try:
        from jevh.config import load_config
        if "sim" not in sim_holder:
            sim_holder["sim"] = SimUser(load_config())
        h, cfg = make_harness(ws, events, task, sim_holder["sim"], asks, arm)
        message = task["prompt"] if arm == "base" else "/goal " + task["prompt"]
        limit = task["limit"] * scale
        watchdog = threading.Timer(limit, h.cancel)
        watchdog.daemon = True
        watchdog.start()
        t = time.time()
        err = None
        try:
            r = h.turn(message, force=PERSONA)
        except Exception as e:  # noqa: BLE001 - a crash is a result
            r, err = None, f"{type(e).__name__}: {e}"
        finally:
            watchdog.cancel()
            h.wait_learning()
        secs = time.time() - t
        usage = (r.usage or {}) if r else {}
        llm = (usage.get("by_kind") or {}).get("llm") or {}
        total = usage.get("total") or {}
        answer = r.answer if r else ""
        row.update({
            "seconds": round(secs, 1), "error": err, "timed_out": bool(r and r.cancelled),
            "step_limit": "reached its step limit" in answer,
            "steps": max([d.get("step", 0) for _, k, d in events if k == "code"] or [0]),
            "model_calls": llm.get("calls", 0), "input": total.get("input", llm.get("input", 0)),
            "output": total.get("output", llm.get("output", 0)), "thinking": total.get("thinking", 0),
            "bounces": sum(1 for _, k, d in events if k == "verify" and d.get("bounced")),
            "compactions": sum(1 for _, k, _ in events if k == "compact"),
            "goal_event": any(k == "goal" for _, k, _ in events),
            "asks": asks, "n_asks": len(asks), "answer": answer[-2500:], **goal_md(ws), **reminders(ws)})
        g = goal_tasks.grade(task, folder)
        row.update({k: v for k, v in g.items() if k not in ("tail",)}, tail=g.get("tail"))
    except Exception as e:  # noqa: BLE001
        row.update(error=f"{type(e).__name__}: {e}", correct=False, score=0.0, passed=0, total=1, seconds=0,
                   steps=0, n_asks=len(asks), asks=asks)
    return row


# ------------------------------------------------------------------------------------------------ report
def load_rows() -> list[dict]:
    return [json.loads(line) for line in ROWS.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if ROWS.exists() else []


def mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.mean(xs) if xs else float("nan")


def compare_pictures(rows: list[dict]) -> list[str]:
    """target | base | goal side by side for each visual task and repeat (runs/goal_swteim/compare/)."""
    from PIL import Image, ImageDraw
    out, made = RUNS / "compare", []
    out.mkdir(parents=True, exist_ok=True)
    for (name, rep) in sorted({(r["task"], r["rep"]) for r in rows if r.get("kind") in ("svg", "3d")}):
        target = RUNS / "ws" / f"{name}__base__r{rep}" / "task" / "target.png"
        if not target.exists():
            target = RUNS / "ws" / f"{name}__goal__r{rep}" / "task" / "target.png"
        if not target.exists():
            continue
        tiles = [("target", Image.open(target).convert("RGB"))]
        for arm in ARMS:
            r = next((x for x in rows if x["task"] == name and x["rep"] == rep and x["arm"] == arm), None)
            shot = RUNS / "ws" / f"{name}__{arm}__r{rep}" / "task" / "_render.png"
            label = f"{arm}: {r.get('score', 0):.2f}" if r else arm
            img = Image.open(shot).convert("RGB").resize(tiles[0][1].size) if shot.exists() and r and r.get("score") \
                else Image.new("RGB", tiles[0][1].size, (40, 40, 40))
            if r and not r.get("score"):
                label += f" ({r.get('why') or 'nothing'})"[:60]
            tiles.append((label, img))
        w, h = tiles[0][1].size
        canvas = Image.new("RGB", (w * len(tiles), h + 28), "white")
        d = ImageDraw.Draw(canvas)
        for i, (label, img) in enumerate(tiles):
            canvas.paste(img, (i * w, 28))
            d.text((i * w + 8, 8), label, fill="black")
        p = out / f"{name}_r{rep}.png"
        canvas.save(p)
        made.append(str(p))
    return made


def report(rows: list[dict] | None = None) -> str:
    rows = load_rows() if rows is None else rows
    if not rows:
        return "no results yet"
    L = [f"/goal (S.W.T.E.I.M.) vs a plain request, live: {len(rows)} runs; code "
         + ", ".join(sorted({r.get('rev') or '?' for r in rows})), ""]

    def line(label, rs):
        if not rs:
            return f"{label:26}  -"
        return (f"{label:26}{len(rs):>5}{sum(bool(r.get('correct')) for r in rs):>4}/{len(rs):<3}"
                f"{mean([r.get('score') for r in rs]):>7.2f}{mean([r.get('seconds') for r in rs]) / 60:>7.1f}"
                f"{mean([r.get('steps') for r in rs]):>7.1f}{mean([r.get('model_calls') for r in rs]):>7.1f}"
                f"{mean([r.get('output') for r in rs]) / 1000:>7.1f}{mean([r.get('input') for r in rs]) / 1e6:>7.2f}"
                f"{sum(1 for r in rs if r.get('n_asks')):>4}/{len(rs):<3}{sum(r.get('n_asks') or 0 for r in rs):>5}"
                f"{sum(bool(r.get('goal_md')) for r in rs):>4}/{len(rs):<3}"
                f"{sum(bool(r.get('timed_out')) for r in rs):>4}{sum(bool(r.get('step_limit')) for r in rs):>5}"
                f"{sum(bool(r.get('error')) for r in rs):>4}")
    head = (f"{'':26}{'runs':>5}{'solved':>7}{'score':>8}{'min':>7}{'steps':>7}{'calls':>7}{'out k':>7}{'in M':>7}"
            f"{'asked':>8}{'qs':>5}{'GOAL.md':>8}{'t/o':>4}{'limit':>5}{'err':>4}")
    groups = [("all tasks", lambda r: True), ("dev tasks", lambda r: not r.get("holdout") and not r.get("regression")),
              ("held-out tasks", lambda r: r.get("holdout")), ("regression (roman)", lambda r: r.get("regression"))]
    for gname, pick in groups:
        sel = [r for r in rows if pick(r)]
        if not sel:
            continue
        L += [f"== {gname}", head, "-" * len(head)]
        for arm in ARMS:
            L.append(line(arm, [r for r in sel if r["arm"] == arm]))
        L.append("")
    L += ["== per task (score: hidden tests passed / all, or the visual score 0..1; mean over repeats)", head, "-" * len(head)]
    for name in goal_tasks.ALL:
        for arm in ARMS:
            rs = [r for r in rows if r["task"] == name and r["arm"] == arm]
            if rs:
                L.append(line(f"{name} {arm}", rs))
    app = [r for r in rows if r.get("kind") == "app"]
    if app:
        L += ["", "== expenses: what the request states vs what only the user's notes say"]
        for arm in ARMS:
            rs = [r for r in app if r["arm"] == arm]
            if rs:
                L.append(f"  {arm:5} stated {mean([r.get('stated') for r in rs]):.1f}/10   askable "
                         f"{mean([r.get('askable') for r in rs]):.1f}/7   (runs {len(rs)}; askable failed: "
                         + "; ".join(",".join(n.replace('test_askable_', '') for n in r.get('askable_failed') or [])
                                     or "none" for r in rs) + ")")
    L += ["", "== per run"]
    for r in sorted(rows, key=lambda r: (goal_tasks.ALL.index(r["task"]) if r["task"] in goal_tasks.ALL else 99,
                                         r["rep"], r["arm"])):
        res = (f"score {r.get('score', 0):.2f}" if r.get("kind") in ("svg", "3d")
               else f"{r.get('passed', 0)}/{r.get('total', 0)}")
        L.append(f"  {r['task']:14} {r['arm']:4} r{r['rep']} {'PASS' if r.get('correct') else 'fail'} {res:11}"
                 f" {r.get('seconds', 0) / 60:5.1f} min {r.get('steps', 0):>3} steps  asked {r.get('n_asks', 0)}"
                 f"{' (step ' + ','.join(str(a['step']) for a in r.get('asks') or []) + ')' if r.get('asks') else ''}"
                 f"  GOAL.md {'yes' if r.get('goal_md') else 'no'}"
                 f"{' ' + str(r.get('goal_ticked', 0)) + '/' + str(r.get('goal_items', 0)) + ' ticked' if r.get('goal_md') else ''}"
                 f"{'  reminded: GOAL.md at ' + str(r['reminded_goal']) if r.get('reminded_goal') else ''}"
                 f"{'  reminded: deliverable at ' + str(r['reminded_deliver']) if r.get('reminded_deliver') else ''}"
                 f"{'  TIMEOUT' if r.get('timed_out') else ''}{'  STEP-LIMIT' if r.get('step_limit') else ''}"
                 f"{'  ERR ' + str(r['error'])[:80] if r.get('error') else ''}"
                 f"{'  (' + r['why'] + ')' if r.get('why') else ''}")
    qs = [(r, a) for r in rows for a in r.get("asks") or []]
    if qs:
        L += ["", "== questions asked (first 300 chars) and the simulated user's answers"]
        for r, a in qs:
            L.append(f"  [{r['task']} {r['arm']} r{r['rep']} step {a['step']}] Q: {a['question'][:300]!r}")
            L.append(f"      A: {a['answer'][:300]!r}")
    L += ["", "solved: every hidden test passed, or the visual score reached its pass mark (svg 0.7, 3d 0.45: untuned).",
          "score: the share of hidden tests passed, or the visual score (0 = a flat image of the target's mean colour, "
          "1 = the target). asked: runs with at least one question; qs: questions in all. t/o: stopped at the time "
          "limit; limit: used all 200 steps."]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", help="comma list of: " + ", ".join(goal_tasks.ALL))
    ap.add_argument("--holdout", action="store_true", help="the held-out tasks only")
    ap.add_argument("--all", action="store_true", help="every task (dev, held out, regression)")
    ap.add_argument("--arms", default="base,goal")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--scale", type=float, default=1.0, help="multiply every task's time limit")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--report", action="store_true", help="summarize this machine's saved rows (runs/), no model")
    ap.add_argument("--offline", action="store_true", help="summarize the committed raw rows (or --out's), no model")
    ap.add_argument("--regrade", action="store_true", help="grade the saved coding runs again (a grader fix), no model")
    _out.add_args(ap)
    a = ap.parse_args()
    dest = _out.Out.of(a)
    if a.offline:
        print(report(json.loads(dest.read(RAW).read_text(encoding="utf-8"))))
        return 0
    if a.regrade:   # a grader fix: grade every saved coding run's folder again (visual scores are left as they are)
        rows = load_rows()
        for r in rows:
            folder = RUNS / "ws" / f"{r['task']}__{r['arm']}__r{r['rep']}" / "task"
            if folder.exists():
                r.update(goal_md(folder.parent))
            if r.get("kind") in ("rulebook", "app", "short") and folder.exists():
                task = {"id": r["task"], "kind": r["kind"], "tests": goal_tasks.tests_for(r["task"])}
                g = goal_tasks.grade(task, folder)
                r.update({k: v for k, v in g.items() if k != "tail"}, tail=g.get("tail"))
            elif r.get("kind") in ("svg", "3d") and folder.exists() and r.get("why") == "embeds the picture":
                # (the first check also caught a scene that only named target.png in a comment: render those again)
                size = (512, 512) if r["kind"] == "svg" else goal_tasks.SCENES[r["task"]]["size"]
                g = goal_tasks.grade({"id": r["task"], "kind": r["kind"], "size": size,
                                      "pass_at": goal_tasks.PASS_AT[r["kind"]]}, folder)
                r.update(g)
        ROWS.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        dest.write(RAW).write_text(json.dumps(rows, indent=1), encoding="utf-8")
        dest.write(SUMMARY).write_text(report(rows), encoding="utf-8")
        print(report(rows))
        return 0
    if a.report:
        rows = load_rows()
        print(report(rows))
        print("\n" + "\n".join(compare_pictures(rows)))
        return 0
    names = (a.tasks.split(",") if a.tasks else goal_tasks.ALL if a.all else goal_tasks.HOLDOUT if a.holdout
             else goal_tasks.DEV + goal_tasks.REGRESSION)
    arms = [x for x in a.arms.split(",") if x]
    items = []
    for rep in range(1, a.reps + 1):
        for i, name in enumerate(names):   # the arm that goes first alternates (a stopped run stays balanced)
            order = arms if (i + rep) % 2 else arms[::-1]
            items += [(name, arm, rep) for arm in order]
    done = {(r["task"], r["arm"], r["rep"]) for r in load_rows()}
    print(f"{len(items)} runs ({len(names)} tasks x {len(arms)} arms x {a.reps} reps)", flush=True)
    if a.dry:
        for it in items:
            print(f"  {it[0]:14} {it[1]:4} r{it[2]}{'  (done)' if it in done else ''}")
        return 0
    RUNS.mkdir(parents=True, exist_ok=True)
    sim: dict = {}
    for n, it in enumerate(items, 1):
        if it in done:
            continue
        print(f"[{n}/{len(items)}] {it[0]} {it[1]} r{it[2]} ... ({time.strftime('%H:%M')})", flush=True)
        row = run_one(*it, sim, a.scale)
        with open(ROWS, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        res = (f"score {row.get('score', 0):.2f}" if row.get("kind") in ("svg", "3d")
               else f"{row.get('passed', 0)}/{row.get('total', 0)}")
        print(f"    {'PASS' if row.get('correct') else 'fail'} {res} {row.get('seconds', 0) / 60:.1f} min "
              f"{row.get('steps', 0)} steps asked {row.get('n_asks', 0)} GOAL.md {row.get('goal_md')}"
              f"{' ERR ' + str(row['error'])[:150] if row.get('error') else ''}", flush=True)
        rows = load_rows()   # the summary is kept current, so a stopped run still leaves one
        dest.write(RAW).write_text(json.dumps(rows, indent=1), encoding="utf-8")
        dest.write(SUMMARY).write_text(report(rows), encoding="utf-8")
    rows = load_rows()
    pics = compare_pictures(rows)
    print(f"raw: {dest.where(dest.write(RAW))}   summary: {dest.where(dest.write(SUMMARY))}")
    print("\n" + report(rows) + "\n\n" + "\n".join(pics))
    return 0


if __name__ == "__main__":
    sys.exit(main())
