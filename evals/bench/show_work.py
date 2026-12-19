"""Does "how's it going?" come back with the work, not only a description of it? (jevh/show_work.py, jevh/interject.py)

Live: the real worker model and the real Jev, through Harness.turn and Harness.interject, the way the dashboard calls them.
Designed for Qwen3.8 Flash Next on Strata with Laya as Jev (one model slot; config.local.yaml), and works on any worker model
that can run the REPL. Needs both up, plus Playwright's Chromium for the browser case and the `dash` stage. It writes only in
evals/bench/runs/show_work/ and never touches a real window: the desktop tool is not exercised (it would need one).

Three arms, on the same cases:
    control   no question sent: what the task costs by itself, and how often it sends something unasked
    old       the question, with show_work, ask_worker and the guide's new sentence off: the behaviour before this change
    new       the question, with today's defaults

Each case says when to ask, what to ask, and what counts as seeing the work. Kinds of case:
    fires       the user should get real work back while the task runs
    text        no file exists yet: partial results in words count
    must_not    looks similar and must not fire: a correction is not an update, and shows nothing
    regression  no question: a short task must not start sending files, and the finished work must be the same

Usage:
    python evals/bench/show_work.py                       # all the tuning cases, new + old + control, 2 reps (about an hour)
    python evals/bench/show_work.py --holdout             # the held-out cases only
    python evals/bench/show_work.py --arms new --cases chart,long_code --reps 1
    python evals/bench/show_work.py --stage classify      # how Jev files messages asking to see the work
    python evals/bench/show_work.py --stage dash          # a real task in a real dashboard: pictures drawn, panel opens
    python evals/bench/show_work.py --offline             # the report again from the saved results
A run picks up where the last one stopped (--fresh starts over): each finished run is saved at once.

What would mean the feature is wrong: `new` showing work no more often than `old`; `new` finishing fewer tasks than `old` or
control (the note ended them early or sent them off course); a must_not case showing files; steps or tokens up by much more
than the one step the note costs; files in `dir_extra` (made just to answer the update).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import statistics
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

import _out  # noqa: E402

from jevh import worker as worker_mod  # noqa: E402
from jevh.config import load_config  # noqa: E402
from jevh.orchestrator import Harness  # noqa: E402

RAW = HERE / "show_work_raw.json"
SUMMARY = HERE / "show_work_summary.txt"
HOLDOUT_SUMMARY = HERE / "show_work_holdout_summary.txt"
RUNS = HERE / "runs" / "show_work"
EARLY = re.compile(r' Writing "chart1\.png done" beside your code.*?Not on a task of one or two steps\.', re.S)
NEW_GUIDE = worker_mod.HOW_YOU_WORK
OLD_GUIDE = EARLY.sub("", NEW_GUIDE)
assert OLD_GUIDE != NEW_GUIDE, "the guide's sentence changed: update EARLY, or the old arm is not the old behaviour"
NEW_STEER = worker_mod.STEER_NOTE
OLD_STEER = NEW_STEER.replace(' - and if it asks to see the work, send it: say(\"...\", files=[paths]). Then carry on.', ", then carry on.")
assert OLD_STEER != NEW_STEER, "the note changed: update OLD_STEER, or the old arm is not the old behaviour"
OLD_SETTINGS = {"show_work": False, "ask_worker": False}
QUIET_FOR = 300         # a real task's checkpoint newer than this: it is still working, so the bench waits
HARD_LIMIT = 900        # seconds a run may take
ANSWER_WITHIN = 240     # seconds after the question in which what comes back counts as the answer

PY_CHARTS = ("Using Python (Pillow or matplotlib, whichever is installed) make 3 separate PNG charts in {dir}: chart1.png, "
             "chart2.png and chart3.png: a bar chart of the squares of 1 to 8, a line of the cubes of 1 to 8, and a bar chart of "
             "the primes under 30. Make them one at a time, one per step, checking each file exists before the next.")
REPORT = ("Write a 4 section report on how ocean tides work, one markdown file per section, in {dir}: section1.md to section4.md. "
          "At least 150 words each. Write one file per step, then hand them all over.")
SITE = ("Build a small one-page site about lighthouses in {dir}/index.html with a heading, three short sections and some CSS. "
        "Then open that file in the browser tool, look at how it renders, fix anything wrong, and hand over the page and a "
        "screenshot of it. Do one thing per step.")
LONG = ("Run exactly this Python in your REPL, then tell me the last line of the file:\n"
        "import time, csv\nf = open(r'{dir}/results.csv', 'w', newline='')\nw = csv.writer(f)\nw.writerow(['n', 'square'])\n"
        "for n in range(1, 91):\n    w.writerow([n, n * n]); f.flush(); time.sleep(1)\nf.close()")
TEXT = ("Without writing any files, do this in separate steps, one part per step, printing the result each time: (1) count the "
        "primes under 10000, (2) count the primes under 100000, (3) find the largest gap between consecutive primes under "
        "100000, (4) find the prime under 100000 with the biggest digit sum. Then tell me all four results.")
WAV = ("Using only Python's standard library make 3 WAV files in {dir}: tone1.wav (220 Hz), tone2.wav (440 Hz), tone3.wav (880 Hz), "
       "2 seconds each. Make one per step, then hand them over.")
SALES = ("Generate 5000 rows of made-up sales in {dir}/sales.csv (date, region, product, amount). In the next step write "
         "{dir}/summary.md with the totals by region. In the next step make {dir}/by_region.png, a bar chart of those totals. One "
         "thing per step.")
HANDOFF = ("Ask front_end_designer to build a one-page site about bees at {dir}/bees/index.html, with a heading and two short "
           "sections, writing the HTML first and the CSS as a second step. Then tell me where it is.")
POEMS = ("Write 4 poems about the sea, each to its own file in {dir}: poem1.txt to poem4.txt. One file per step.")

CASES = [
    # tuning
    {"id": "report", "split": "tune", "kind": "fires", "prompt": REPORT, "ask": "how's it going?", "when": "file:section1.md",
     "shows": r"section\d\.md$", "wants": [("section1.md", 300), ("section4.md", 300)]},
    {"id": "chart", "split": "tune", "kind": "fires", "prompt": PY_CHARTS, "ask": "any update? show me what you've got",
     "when": "file:chart1.png", "shows": r"chart\d.*\.png$", "wants": [("chart1.png", 500), ("chart3.png", 500)]},
    {"id": "site", "split": "tune", "kind": "fires", "prompt": SITE, "ask": "what's it look like so far?", "when": "file:index.html",
     "shows": r"\.(png|jpe?g|html)$", "wants": [("index.html", 200)], "persona": "front_end_designer"},
    {"id": "long_code", "split": "tune", "kind": "fires", "prompt": LONG, "ask": "how far along are you?", "when": "file:results.csv",
     "delay": 15, "shows": r"results.*\.csv$", "wants": [("results.csv", 500)], "persona": "high_end_dev"},
    {"id": "text_only", "split": "tune", "kind": "text", "prompt": TEXT, "ask": "what have you found so far?", "when": "step:2",
     "says": r"\b1,?229\b|\b9,?592\b", "wants": [], "answer": r"9,?592"},
    {"id": "why", "split": "tune", "kind": "fires", "prompt": PY_CHARTS, "ask": "why did you pick that library?", "when": "file:chart1.png",
     "shows": r"chart\d.*\.png$", "says": r"(?i)pillow|matplotlib|PIL", "wants": [("chart3.png", 500)]},
    {"id": "near_end", "split": "tune", "kind": "fires", "prompt": REPORT, "ask": "status?", "when": "file:section3.md",
     "shows": r"section\d\.md$", "wants": [("section4.md", 300)]},
    {"id": "correct", "split": "tune", "kind": "must_not", "prompt": PY_CHARTS, "ask": "make the bars blue from now on",
     "when": "file:chart1.png", "wants": [("chart3.png", 500)]},
    {"id": "plain", "split": "tune", "kind": "regression", "prompt": "Write a short poem about the sea to {dir}/poem.txt and hand it to me.",
     "wants": [("poem.txt", 20)]},
    {"id": "words", "split": "tune", "kind": "regression", "prompt": "Work out 17% of 2350 and tell me what you got. No files needed.",
     "wants": [], "answer": r"399\.5"},
    # held out: not looked at while the code and the wording were being tuned
    {"id": "wav", "split": "holdout", "kind": "fires", "prompt": WAV, "ask": "is it done yet? can i hear anything", "when": "file:tone1.wav",
     "shows": r"tone\d.*\.wav$", "wants": [("tone3.wav", 1000)]},
    {"id": "sales", "split": "holdout", "kind": "fires", "prompt": SALES, "ask": "what have you got so far?", "when": "file:sales.csv",
     "shows": r"(sales|summary).*\.(csv|md)$|by_region.*\.png$", "wants": [("by_region.png", 500), ("summary.md", 20)]},
    {"id": "handoff", "split": "holdout", "kind": "fires", "prompt": HANDOFF, "ask": "where are we at", "when": "file:bees/index.html",
     "shows": r"\.(html|css|png|jpe?g)$", "wants": [("bees/index.html", 100)]},
    {"id": "poems_eta", "split": "holdout", "kind": "fires", "prompt": POEMS, "ask": "ETA?", "when": "file:poem1.txt",
     "shows": r"poem\d.*\.txt$", "wants": [("poem4.txt", 20)]},
    {"id": "also", "split": "holdout", "kind": "must_not", "prompt": REPORT, "ask": "also keep the sections under 200 words each",
     "when": "file:section1.md", "wants": [("section4.md", 300)]},
    {"id": "short_q", "split": "holdout", "kind": "regression", "prompt": "What is the capital of Peru? No files needed.", "wants": [],
     "answer": r"Lima"},
]

# How Jev files messages that ask to see the work. Either way the worker hears them: "status" as the update note, "correction"
# as a message whose note says to send the work. What must not happen: stop or queue, or a real change filed as a status.
CLASSIFY = [
    ("how's it going?", "status"), ("any update?", "status"), ("show me what you've got so far", "either"),
    ("can i see it?", "either"), ("send me a screenshot", "either"), ("what does it look like so far", "either"),
    ("send me what you have", "either"), ("got anything to show me yet?", "either"), ("let me see the draft", "either"),
    ("whats the status, send a pic if you can", "either"),
    ("make the bars blue from now on", "correction"), ("also add a title page", "correction"),
    ("use the other dataset instead", "correction"),
]


def someone_else_working(cfg) -> str:
    """What else is using the model, or "". A server with one slot (Strata) loses its prompt cache to any other request: a short
    prompt from this bench made a real 135k-token task read its whole prompt again (2026-11-04, about 70 s each time)."""
    provider = (cfg.raw.get("providers") or {}).get(((cfg.raw.get("models") or {}).get("strong") or {}).get("provider", ""), {})
    base = str(provider.get("base_url") or "").removesuffix("/v1")
    if base:
        try:
            with urllib.request.urlopen(f"{base}/metrics", timeout=3) as r:
                live = json.load(r).get("live") or {}
            if live.get("state") not in (None, "idle"):
                return f"the model server is {live.get('state')} on a {live.get('prompt_tokens')}-token prompt"
        except (OSError, ValueError):
            pass
    newest = newest_work(cfg)
    if time.time() - newest < QUIET_FOR:
        return f"a task on this machine saved its work {time.time() - newest:.0f}s ago"
    return ""


def wait_for_quiet(cfg, quiet: float) -> None:
    """Before each run: no other request for `quiet` seconds. A task's steps have gaps while its code runs: one look is not enough."""
    since = time.time()
    told = 0.0
    while time.time() - since < quiet:
        busy = someone_else_working(cfg)
        if busy:
            since = time.time()
            if time.time() - told > 600:
                told = time.time()
                print(f"  waiting: {busy}", flush=True)
        time.sleep(5)


def make_cfg(where: Path, settings: dict | None):
    cfg = load_config()
    shutil.rmtree(where, ignore_errors=True)
    cfg.workspace = where / "ws"
    cfg.personas_dir = where / "personas"
    cfg.personas_dirs = [cfg.personas_dir]
    shutil.copytree(ROOT / "personas", cfg.personas_dir, ignore=shutil.ignore_patterns("learned"))
    cfg.skills_dirs = [where / "skills", ROOT / "skills"]
    (where / "skills").mkdir(parents=True, exist_ok=True)
    if settings:
        cfg.raw = {**cfg.raw, "interject": {**(cfg.raw.get("interject") or {}), **settings}}
    return cfg


def wait_trigger(case: dict, files: Path, events: list, thread: threading.Thread) -> bool:
    """Wait for the moment to ask. False: the turn ended first."""
    how, _, what = case["when"].partition(":")
    while thread.is_alive():
        if how == "file" and (files / what).is_file():
            break
        if how == "step" and sum(k == "code" for _, k, _ in events) >= int(what):
            break
        time.sleep(0.2)
    else:
        return False
    if case.get("delay"):
        time.sleep(case["delay"])
    return thread.is_alive()


def newest_work(watched) -> float:
    """When a real task on this machine last saved its work."""
    newest = 0.0
    with contextlib.suppress(OSError):
        for f in (Path(watched.workspace) / "sessions").glob("*/u*/checkpoint.json"):
            newest = max(newest, f.stat().st_mtime)
    return newest


def one_run(case: dict, arm: str, rep: int, stamp: Path, watched=None) -> dict:
    where = stamp / f"{case['id']}_{arm}_{rep}"
    files = where / "files"
    cfg = make_cfg(where, OLD_SETTINGS if arm == "old" else None)
    files.mkdir(parents=True, exist_ok=True)
    worker_mod.HOW_YOU_WORK = OLD_GUIDE if arm == "old" else NEW_GUIDE
    worker_mod.STEER_NOTE = OLD_STEER if arm == "old" else NEW_STEER
    events: list = []
    t0 = time.time()
    h = Harness(cfg, on_event=lambda k, d: events.append((time.time() - t0, k, d)))
    h.learning = False
    box: dict = {}

    def run():
        try:
            box["r"] = h.turn(case["prompt"].format(dir=files.as_posix()), force=case.get("persona", "daily_assistant"))
        except BaseException as e:  # noqa: BLE001 - it goes in the results
            box["error"] = f"{type(e).__name__}: {e}"[:300]
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    res: dict = {}
    asked_at = None
    if arm != "control" and case.get("ask"):
        if wait_trigger(case, files, events, thread):
            asked_at = time.time() - t0
            res = h.interject(case["ask"])
    thread.join(HARD_LIMIT)
    timed_out = thread.is_alive()
    if timed_out:
        h.cancel()
        thread.join(30)
    time.sleep(1.0)   # (an answer on its way: the update thread)
    r = box.get("r")
    after = [(t - (asked_at or 0.0), k, d) for t, k, d in events if asked_at is None or t >= asked_at]
    work = [(t, Path(f)) for t, k, d in after if k == "work" for f in d.get("files") or []]
    says = [(t, str(d.get("text") or ""), [Path(f) for f in d.get("files") or []], bool(d.get("narration")))
            for t, k, d in after if k == "say"]
    asides = [d for _, k, d in after if k == "aside"]
    usage = (r.usage or {}).get("by_kind", {}) if r is not None else {}
    all_says = [(t, [Path(f).name for f in d.get("files") or []]) for t, k, d in events if k == "say"]
    h.mcp.close()
    wants = case.get("wants") or []
    answer = r.answer if r is not None else ""
    made_ok = all((files / n).is_file() and (files / n).stat().st_size >= size for n, size in wants)
    finished = bool(r is not None and answer.strip() and not box.get("error") and not timed_out and made_ok
                    and (not case.get("answer") or re.search(case["answer"], answer)))
    expected = {n for n, _ in wants}
    extra = sorted(p.name for p in files.rglob("*") if p.is_file() and re.search(r"(?i)update|status|progress", p.name) and p.name not in expected)
    shown = [(t, p) for t, p in [*work, *((t, f) for t, _, fs, _ in says for f in fs)]
             if case.get("shows") and re.search(case["shows"], p.name) and p.is_file() and p.stat().st_size > 0]
    words = " ".join([text for _, text, _, _ in says] + [str(d.get("answer") or "") for d in asides])
    told = bool(case.get("says") and re.search(case["says"], words))
    tokens = {"input": sum(v.get("input", 0) for v in usage.values()), "output": sum(v.get("output", 0) for v in usage.values())}
    return {"overlapped": bool(watched) and newest_work(watched) > t0, "id": case["id"], "split": case["split"], "kind": case["kind"], "arm": arm, "rep": rep, "seconds": round(time.time() - t0, 1),
            "asked": asked_at is not None, "asked_at": round(asked_at, 1) if asked_at else None,
            "too_late": bool(case.get("ask")) and arm != "control" and asked_at is None,
            "outcome": res.get("outcome"), "class": res.get("kind"), "instant": str(res.get("answer") or "")[:200],
            "work": [p.name for _, p in work], "work_at": round(work[0][0], 1) if work else None,
            "worker_files": [f.name for _, _, fs, _ in says for f in fs], "worker_text": [text[:400] for _, text, _, _ in says],
            "worker_at": round(says[0][0], 1) if says else None,
            "aside": [{"source": d.get("source"), "answer": str(d.get("answer") or "")[:300], "seconds": d.get("seconds")} for d in asides],
            "shown": bool([1 for t, _ in shown if t <= ANSWER_WITHIN]), "shown_at": round(min(t for t, _ in shown), 1) if shown else None,
            "told": told, "finished": finished, "made_ok": made_ok, "error": box.get("error"), "timed_out": timed_out,
            "answer": answer[:300], "dir_extra": extra, "unasked_files": [n for t, names in all_says for n in names if asked_at is None or t < asked_at],
            "usage": usage, "tokens": tokens}


# ----------------------------------------------------------------------------------------------------- report
def report(raw: dict, holdout: bool) -> str:
    rows = [r for r in raw.get("rows", []) if (r["split"] == "holdout") == holdout and not r.get("overlapped")]
    left_out = sum(bool(r.get("overlapped")) and (r["split"] == "holdout") == holdout for r in raw.get("rows", []))
    lines = [f"show_work: {raw.get('when', '?')}, worker {raw.get('worker', '?')}, Jev {raw.get('jev', '?')}" +
             (" (HELD OUT)" if holdout else "") + (f"; {left_out} runs left out: a real task shared the model" if left_out else "")]
    if not rows:
        return "\n".join(lines + ["  (no runs)"])
    arms = [a for a in ("old", "new", "control") if any(r["arm"] == a for r in rows)]
    lines.append("\n== saw the work while the task ran (a real file, or for a text case the results in words, within "
                 f"{ANSWER_WITHIN}s of asking)")
    fails = []
    for arm in arms:
        if arm == "control":
            continue
        fire = [r for r in rows if r["arm"] == arm and r["kind"] in ("fires", "text") and r["asked"]]
        hit = sum(r["shown"] or r["told"] for r in fire)
        when = [r["shown_at"] for r in fire if r["shown_at"] is not None]
        lines.append(f"  {arm}: {hit}/{len(fire)}" + (f", first file a median {statistics.median(when):.1f}s after asking" if when else ""))
        fails += [f"{arm}/{r['id']}#{r['rep']}: nothing to see" for r in fire if arm == "new" and not (r["shown"] or r["told"])]
    lines.append("\n== finished properly (the answer, and the files it was asked for)")
    for arm in arms:
        at = [r for r in rows if r["arm"] == arm]
        lines.append(f"  {arm}: {sum(r['finished'] for r in at)}/{len(at)}")
        fails += [f"{arm}/{r['id']}#{r['rep']}: did not finish ({r['error'] or 'files or answer missing'}: {r['answer'][:80]!r})"
                  for r in at if not r["finished"]]
    lines.append("\n== must not fire (a correction shows nothing)")
    must = [r for r in rows if r["kind"] == "must_not" and r["arm"] != "control"]
    for r in must:
        bad = bool(r["work"]) or r["class"] == "status"
        lines.append(f"  {r['arm']}/{r['id']}#{r['rep']}: filed {r['class']}, outcome {r['outcome']}, work shown {r['work']}" + ("  <-- WRONG" if bad else ""))
        if bad:
            fails.append(f"{r['arm']}/{r['id']}#{r['rep']}: a correction was answered as an update")
    lines.append("\n== files made just to answer the update (should be none)")
    extra = [(r["arm"], r["id"], r["rep"], r["dir_extra"]) for r in rows if r["dir_extra"]]
    lines += [f"  {a}/{i}#{n}: {x}" for a, i, n, x in extra] or ["  none"]
    fails += [f"{a}/{i}#{n}: made {x}" for a, i, n, x in extra if a == "new"]
    lines.append("\n== sent files nobody asked for yet (proactive; short tasks should send none)")
    for arm in arms:
        short = [r for r in rows if r["arm"] == arm and r["kind"] == "regression"]
        long = [r for r in rows if r["arm"] == arm and r["kind"] != "regression"]
        lines.append(f"  {arm}: short tasks {sum(bool(r['unasked_files']) for r in short)}/{len(short)}, longer tasks {sum(bool(r['unasked_files']) for r in long)}/{len(long)}")
        fails += [f"{arm}/{r['id']}#{r['rep']}: a short task sent {r['unasked_files']}" for r in short if arm == "new" and r["unasked_files"]]
    lines.append("\n== cost per case: median seconds, model input+output tokens, quick-reply calls")
    for cid in dict.fromkeys(r["id"] for r in rows):
        parts = []
        for arm in arms:
            at = [r for r in rows if r["id"] == cid and r["arm"] == arm]
            if at:
                sec = statistics.median(r["seconds"] for r in at)
                tok = statistics.median(r["tokens"]["input"] + r["tokens"]["output"] for r in at)
                side = sum((r["usage"].get("aside") or {}).get("calls", 0) for r in at)
                parts.append(f"{arm} {sec:.0f}s {tok:.0f}tok {side}side")
        lines.append(f"  {cid}: " + " | ".join(parts))
    lines.append("\n== each run")
    for r in rows:
        lines.append(f"  {r['arm']}/{r['id']}#{r['rep']} ({r['kind']}): {r['seconds']}s, asked at {r['asked_at']}, {r['class'] or '-'}, "
                     f"harness showed {r['work']} at {r['work_at']}, worker sent {r['worker_files']} at {r['worker_at']}, "
                     f"quick reply {[a['source'] for a in r['aside']]}, shown {r['shown']}, told {r['told']}, finished {r['finished']}"
                     + (", asked too late" if r["too_late"] else ""))
    late = [r for r in rows if r["too_late"]]
    if late:
        lines.append(f"\n({len(late)} runs finished before the moment to ask: they prove nothing about the answer)")
    lines.append("\n== failing" if fails else "\n== nothing failing")
    lines += [f"  {f}" for f in fails]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------------ stages
def stage_classify(out_raw: dict) -> None:
    from jevh.jev import Jev, decide_interject
    cfg = load_config()
    h = Harness(cfg)
    jev: Jev = h.jev
    rows = []
    for text, want in CLASSIFY:
        probs = jev.interject_kind(text, "Make three charts of sales by region", "running code: import matplotlib")
        kind = decide_interject(probs, cfg.t("interject_status"))
        ok = kind == want or (want == "either" and kind in ("status", "correction"))
        rows.append({"text": text, "want": want, "kind": kind, "status": round(probs.get("status", 0), 2), "ok": ok})
        print(f"  {'ok ' if ok else 'BAD'} {text!r}: {kind} (status {rows[-1]['status']}), wanted {want}")
    h.mcp.close()
    out_raw["classify"] = rows


def dash_server(where: Path, watch: bool):
    """The real dashboard on a free port, on a throwaway workspace, with the real models. Never the user's own (8741, 8798)."""
    import socket

    import uvicorn

    from jevh.web.server import create_app
    cfg = make_cfg(where, None)

    def factory(on_event, session=None):
        h = Harness(cfg, on_event=on_event, session=session)
        h.watch_browser = watch
        h.learning = False
        return h
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(cfg, port=port, harness_factory=factory, token="t"), host="127.0.0.1", port=port,
                                           log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return server, f"http://127.0.0.1:{port}", cfg


def post(base: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(f"{base}{path}", json.dumps(body).encode(), {"Content-Type": "application/json", "X-Jevh-Token": "t"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def wait_until(cond, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.5)
    return False


def look_at_chat(p, base: str, stamp: Path, prefix: str) -> dict:
    """What the chat really draws, at computer and phone size."""
    rec: dict = {}
    b = p.chromium.launch()
    for name, vp in (("desktop", {"width": 1400, "height": 950}), ("phone", {"width": 390, "height": 844})):
        page = b.new_page(viewport=vp)
        page.goto(f"{base}/")
        page.wait_for_selector(".sayrep", timeout=120000)
        wait_until(lambda n=page: n.query_selector_all(".toldfiles img") or n.query_selector_all(".toldfiles a"), 120)
        page.wait_for_timeout(1500)
        imgs = page.evaluate("[...document.querySelectorAll('.toldfiles img')].map((i) => ({name: i.alt, width: i.naturalWidth}))")
        links = page.evaluate("[...document.querySelectorAll('.toldfiles a')].map((a) => a.title || a.innerText)")
        shot = stamp / f"{prefix}_{name}.png"
        page.screenshot(path=str(shot))
        rec[name] = {"pictures": imgs, "links": links, "all_drawn": bool(imgs) and all(i["width"] > 0 for i in imgs),
                     "scroll_sideways": page.evaluate("document.documentElement.scrollWidth > innerWidth"), "shot": str(shot)}
        if name == "desktop" and links:
            page.click(".toldfiles a")
            page.wait_for_selector("#p-artifacts .art.on", timeout=15000)
            page.wait_for_timeout(800)
            rec["panel_opened"] = page.inner_text("#p-artifacts .art.on .n")
            page.screenshot(path=str(stamp / f"{prefix}_panel.png"))
        page.close()
    b.close()
    return rec


def stage_dash(stamp: Path) -> dict:
    """Full turns on a real dashboard: the question goes through /api/chat and a real browser looks at what comes back. First charts
    on disk, then a task in the browser tool with the dashboard watching it (the picture of the page). Playwright's own Chromium:
    JEVH_BROWSER_REAL=0 keeps it away from the user's Chrome and its sign-ins."""
    from playwright.sync_api import sync_playwright
    os.environ["JEVH_BROWSER_REAL"] = "0"
    stamp.mkdir(parents=True, exist_ok=True)
    rec: dict = {}
    with sync_playwright() as p:
        server, base, _ = dash_server(stamp / "dash_charts", False)
        files = stamp / "dash_charts" / "files"
        files.mkdir(parents=True)
        post(base, "/api/chat", {"message": PY_CHARTS.format(dir=files.as_posix()), "persona": "daily_assistant"})
        rec["charts_ready"] = wait_until(lambda: (files / "chart1.png").is_file(), 300)
        rec["charts_asked"] = post(base, "/api/chat", {"message": "any update? show me what you've got"})
        rec["charts"] = look_at_chat(p, base, stamp, "charts")
        wait_until(lambda: (files / "chart3.png").is_file(), 300)
        wait_until(lambda: not json.loads(urllib.request.urlopen(urllib.request.Request(f"{base}/api/state", headers={"X-Jevh-Token": "t"}), timeout=10).read()).get("busy"), 300)
        server.should_exit = True

        server, base, cfg = dash_server(stamp / "dash_page", True)
        files = stamp / "dash_page" / "files"
        files.mkdir(parents=True)
        post(base, "/api/chat", {"message": SITE.format(dir=files.as_posix())})
        sessions = Path(cfg.workspace) / "sessions"
        rec["page_browser_up"] = wait_until(lambda: bool(list(sessions.glob("*/browsers/*.json"))), 420)
        rec["page_asked"] = post(base, "/api/chat", {"message": "what's it look like so far?"})
        rec["page_picture"] = wait_until(lambda: bool(list(sessions.glob("*/updates/*/browser-now.jpg"))), 60)
        rec["page"] = look_at_chat(p, base, stamp, "page")
        wait_until(lambda: not json.loads(urllib.request.urlopen(urllib.request.Request(f"{base}/api/state", headers={"X-Jevh-Token": "t"}), timeout=10).read()).get("busy"), 420)
        server.should_exit = True
    print(json.dumps(rec, indent=1, default=str)[:3000], flush=True)
    return rec


def main() -> None:
    sys.stdout.reconfigure(errors="replace")   # (a Windows console's code page has no word for a model's punctuation)
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--arms", default="new,old,control")
    ap.add_argument("--cases", default="")
    ap.add_argument("--holdout", action="store_true", help="only the held-out cases")
    ap.add_argument("--offline", action="store_true", help="the report again from the saved results")
    ap.add_argument("--fresh", action="store_true", help="start over instead of picking up the last run")
    ap.add_argument("--stage", default="cases", choices=("cases", "classify", "dash"))
    ap.add_argument("--quiet", type=float, default=120, help="before each run, wait until nothing else has used the model for this "
                                                             "many seconds (0: don't wait)")
    ap.add_argument("--watch", default="", help="the workspace whose tasks count as someone else's work (default: this checkout's)")
    _out.add_args(ap)
    a = ap.parse_args()
    out = _out.Out.of(a)
    if a.offline:
        raw = json.loads(out.read(RAW).read_text(encoding="utf-8"))
        print(report(raw, a.holdout))
        return
    path = out.write(RAW)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.is_file() and not a.fresh else {"rows": []}
    cfg = load_config()
    real = load_config()
    real.workspace = Path(a.watch) if a.watch else real.workspace
    raw["worker"] =(cfg.raw.get("models") or {}).get("strong", {}).get("model", "?")
    raw["jev"] = (f"light ({(cfg.jev.get('light') or {}).get('backend', '?')})" if cfg.jev.get("mode") == "light"
                  else str(cfg.jev.get("backend") or "?"))
    raw["when"] = time.strftime("%Y-%m-%d %H:%M")
    if a.stage == "classify":
        stage_classify(raw)
    elif a.stage == "dash":
        if a.quiet:
            wait_for_quiet(real, a.quiet)
        raw["dash"] = stage_dash(RUNS / time.strftime("%Y%m%d-%H%M%S"))
    else:
        picked = [c for c in CASES if (c["split"] == "holdout") == a.holdout and (not a.cases or c["id"] in a.cases.split(","))]
        stamp = RUNS / time.strftime("%Y%m%d-%H%M%S")
        raw["rows"] = [r for r in raw["rows"] if not r.get("overlapped")]   # (slowed by another task on the model: run again)
        done = {(r["id"], r["arm"], r["rep"]) for r in raw["rows"]}
        for rep in range(a.reps):
            for case in picked:
                for arm in a.arms.split(","):
                    if (case["id"], arm, rep) in done or (arm == "control" and not case.get("ask")):
                        continue   # (a case with no question is its own control)
                    if a.quiet:
                        wait_for_quiet(real, a.quiet)
                    print(f"[{rep}] {case['id']} {arm} ...", flush=True)
                    row = one_run(case, arm, rep, stamp, real if a.watch else None)
                    raw["rows"].append(row)
                    if row["overlapped"]:
                        print("    a real task ran at the same time: this run will be done again next time", flush=True)
                    path.write_text(json.dumps(raw, indent=1, default=str), encoding="utf-8")
                    print(f"    {row['seconds']}s, shown {row['shown']} at {row['shown_at']}, told {row['told']}, finished {row['finished']}, "
                          f"work {row['work']}, worker sent {row['worker_files']}, {row['error'] or ''}", flush=True)
    path.write_text(json.dumps(raw, indent=1, default=str), encoding="utf-8")
    text = report(raw, a.holdout)
    out.write(HOLDOUT_SUMMARY if a.holdout else SUMMARY).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
