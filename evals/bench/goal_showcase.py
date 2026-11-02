"""/goal showcase, judged by hand: each /goal wording builds the same big thing with no time limit and no real step limit,
and Jed compares the results. Not scored: the point is to see what each one makes of a request too big to finish in a
bench run's 35-40 minutes.

    python evals/bench/goal_showcase.py                       # v1, v2, v2 + reminders, one after another
    python evals/bench/goal_showcase.py --arms goal2          # one of them
    python evals/bench/goal_showcase.py --dry                 # the plan; nothing runs
    python evals/bench/goal_showcase.py --report              # what each run did, from its saved result

Arms as in evals/bench/goal_swteim.py: goal = goal.method v1, goal2 = v2, goal3 = v2 + goal.remind. Each gets
"/goal <REQUEST>" (Jed's words, 2026-10-27, plus the folder to build in) through Harness.turn on high_end_dev with the
web and browser tools, 10,000 steps (no run gets near it) and no watchdog. The harness's own stall check stays on (it
stops a worker that repeats the same attempt after being warned). The worker's questions go to the same simulated user
as the bench, with notes that leave every choice to the assistant. Designed for Qwen3.8-Flash-Next on Strata with light
Jev; the runs share one model server, so they go one after another.

Results: runs/goal_swteim/showcase/<arm>/game/ (what was built), result.json (time, steps, model calls, tokens,
questions and answers, reminders, the final answer) and showcase.txt beside them.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import goal_swteim as bench  # noqa: E402

OUT = bench.RUNS / "showcase"
REQUEST = "make a production ready 3d racing game with a campaign and upgrades"
ARMS = ("goal", "goal2", "goal3")
LABEL = {"goal": "v1", "goal2": "v2", "goal3": "v2 + reminders"}
STEPS = 10_000
NOTES = """You are away until this evening and will try the finished game yourself when you get home.
Every choice is the assistant's call: whatever it proposes as its default is fine, and you trust its judgement.
It should be a complete, polished game you can play on this Windows PC, and easy to start.
Installing packages inside the game's folder is fine; don't change anything outside it."""


def run_arm(arm: str, sim: dict) -> dict:
    ws = OUT / arm
    if ws.exists():
        shutil.rmtree(ws, ignore_errors=True)
    folder = ws / "game"
    folder.mkdir(parents=True)
    prompt = f"{REQUEST}. Put it in {str(folder).replace(chr(92), '/')}."
    task = {"prompt": prompt, "notes": NOTES, "tools": ["web", "browser"]}
    events: list = []
    asks: list = []
    bench.STEPS = STEPS   # (make_harness reads it for goal.max_steps and the persona's step limit)
    if "sim" not in sim:
        from jevh.config import load_config
        sim["sim"] = bench.SimUser(load_config())
    h, cfg = bench.make_harness(ws, events, task, sim["sim"], asks, arm)
    t = time.time()
    err = None
    try:
        r = h.turn("/goal " + prompt, force=bench.PERSONA)
    except Exception as e:  # noqa: BLE001 - a crash is a result
        r, err = None, f"{type(e).__name__}: {e}"
    finally:
        h.wait_learning()
    usage = (r.usage or {}) if r else {}
    llm = (usage.get("by_kind") or {}).get("llm") or {}
    total = usage.get("total") or {}
    files = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file() and "node_modules" not in p.parts)
    row = {"arm": arm, "label": LABEL[arm], "prompt": prompt, "started": time.strftime("%Y-%m-%d %H:%M", time.localtime(t)),
           "hours": round((time.time() - t) / 3600, 2), "error": err,
           "steps": max([d.get("step", 0) for _, k, d in events if k == "code"] or [0]),
           "model_calls": llm.get("calls", 0), "input": total.get("input", llm.get("input", 0)),
           "output": total.get("output", llm.get("output", 0)),
           "compactions": sum(1 for _, k, _ in events if k == "compact"),
           "bounces": sum(1 for _, k, d in events if k == "verify" and d.get("bounced")),
           "stalled": bool(r and "kept repeating the same attempt" in (r.answer or "")),
           "asks": asks, "answer": (r.answer if r else "")[-6000:], "artifacts": list(r.artifacts) if r else [],
           "files": files[:400], "n_files": len(files), **bench.goal_md(ws), **bench.reminders(ws)}
    (ws / "result.json").write_text(json.dumps(row, indent=1), encoding="utf-8")
    return row


def report() -> str:
    L = [f"/goal showcase: \"{REQUEST}\" (no time limit, {STEPS:,} steps), judged by hand", ""]
    for arm in ARMS:
        f = OUT / arm / "result.json"
        if not f.exists():
            L.append(f"{LABEL[arm]:15} not run yet")
            continue
        r = json.loads(f.read_text(encoding="utf-8"))
        L += [f"== {r['label']} ({arm}): {r['hours']} h, {r['steps']} steps, {r['model_calls']} model calls, "
              f"{r['input'] / 1e6:.1f}M in / {r['output'] / 1e3:.0f}k out tokens, {r['compactions']} compactions, "
              f"{r['n_files']} files{', STALLED' if r['stalled'] else ''}{', ERROR ' + r['error'] if r['error'] else ''}",
              f"   folder: {OUT / arm / 'game'}",
              f"   asked {len(r['asks'])} question(s); GOAL.md {'yes' if r.get('goal_md') else 'no'}"
              f"{'; reminded about GOAL.md at ' + str(r['reminded_goal']) if r.get('reminded_goal') else ''}"
              f"{'; about the deliverable at ' + str(r['reminded_deliver']) if r.get('reminded_deliver') else ''}"]
        for a in r["asks"]:
            L += [f"   Q (step {a['step']}): {a['question'][:400]!r}", f"   A: {a['answer'][:300]!r}"]
        L += ["   final answer (end):", "   " + r["answer"][-1500:].replace("\n", "\n   "), ""]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arms", default=",".join(ARMS))
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    arms = [x for x in a.arms.split(",") if x]
    if a.report:
        print(report())
        return 0
    for arm in arms:
        print(f"{LABEL[arm]:15} /goal {REQUEST}. Put it in {OUT / arm / 'game'}.")
    if a.dry:
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    sim: dict = {}
    for arm in arms:
        if (OUT / arm / "result.json").exists():
            print(f"{LABEL[arm]}: already done, skipped", flush=True)
            continue
        print(f"{LABEL[arm]} started {time.strftime('%H:%M')}", flush=True)
        row = run_arm(arm, sim)
        print(f"{LABEL[arm]} done: {row['hours']} h, {row['steps']} steps, {row['n_files']} files"
              f"{' ERR ' + row['error'] if row['error'] else ''}", flush=True)
        (OUT / "showcase.txt").write_text(report(), encoding="utf-8")
    print(report())
    return 0


if __name__ == "__main__":
    sys.exit(main())
