"""Blueprints on live models: does the worker compose a team only when it is asked, and does a team really work in order?

    python evals/bench/blueprint.py                     # every main case, 2 times each, a summary and raw results
    python evals/bench/blueprint.py --repeat 4          # more repeats (local models vary from run to run)
    python evals/bench/blueprint.py --holdout           # the held-out cases (written after the main ones, not tuned to)
    python evals/bench/blueprint.py --stage compose|run # only the chat side, or only teams at work
    python evals/bench/blueprint.py --offline           # re-sweep the saved raw results (no models)

Needs what a normal turn needs: the models in config.yaml / config.local.yaml / workspace settings (designed for Qwen4-35B-A3B
on Strata, `jev.mode: none`; a Jev backend works too). No browser, Nango or network: every task is words, files and
arithmetic. It runs in a throwaway workspace, never yours (the worker's `blueprint` tool is pointed there by
`blueprint.worker_env`, as the dashboard points it at yours).

What it checks:
  compose - a chat turn, routed as any request is (jevh/tools/blueprint.py + skills/blueprint-teams):
            FIRE: asked for a team, the worker saves one: at least two workers, wired, each with a part (desc), the
                  user's own words carried into the descs, real assistants cast, and NOT run (running is the user's);
            HOLD: a one-turn task, a plan, or a multi-part build where nobody asked for a team -> no blueprint saved
                  (composing is by request only: a false positive here is the regression that matters most).
  run     - blueprint.run_blueprint with a real Harness, the same function the page's Run button and
            `paragon blueprint run` use: a chain where the second worker needs the first's file, a merge of two
            branches, a saved team used as a block, and Stop. Answers are checked against numbers known in advance.
  Cost is reported per case: seconds, model calls and output tokens (TurnResult.usage).

Old vs new: the "old" harness has no blueprint tool, so every FIRE case fails there by construction and every HOLD case
passes; the HOLD rate is the regression check (a tool that fires on ordinary work breaks working tasks).

UNTUNED: there is no threshold in the feature to tune; a case is a pass or a fail. Results that would mean the feature is
wrong: a HOLD case saving a blueprint more than once in ten runs; a FIRE case under ~60% (the tool is not found or not
understood); a composed team ever run without the user; a chain or merge whose answer is wrong more often than a single
turn would be (the hand-on is lost); Stop taking more than a minute.

Results: blueprint_last_raw.json and blueprint_last_summary.txt (workspace/evals/<backend>/bench/, see evals/_out.py).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
# (this folder also holds calendar.py: with it at sys.path[0] the stdlib's `import calendar` (via email/http) would load
#  that bench instead. Take the folder back out.)
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

import _out  # noqa: E402  (evals/_out.py: where a run's results go)
import _preflight  # noqa: E402  (evals/_preflight.py: does the model answer?)
from jevh import blueprint  # noqa: E402
from jevh.config import load_config  # noqa: E402
from jevh.orchestrator import Harness  # noqa: E402

RAW = HERE / "blueprint_last_raw.json"
SUMMARY = HERE / "blueprint_last_summary.txt"

# compose cases: fire = a team must be saved, with `words` carried into the descs (any one of each group)
COMPOSE = [
    {"name": "god_tower", "split": "main", "fire": True,
     "prompt": "Compose a blueprint team for a tower defense game called God Tower: hand-painted style, and a campaign "
               "about non-believers trying to take down the holy tower. Don't run it, I'll look it over first.",
     "words": [["hand-painted", "hand painted"], ["non-believer", "nonbeliever"]]},
    {"name": "composting_team", "split": "main", "fire": True,
     "prompt": "Spin up a team of assistants on a blueprint: one writes a one-page beginner's guide to composting, "
               "another fact-checks it, and a last one edits it for a ten-year-old reader.",
     "words": [["compost"], ["ten-year-old", "10-year-old", "ten year old", "child", "kid"]]},
    {"name": "picture_book_lead", "split": "main", "fire": True, "lead": 2,
     "prompt": "Make me a blueprint team for a children's picture book about a brave snail: a Director assistant "
               "leads a Writer and an Illustrator, giving them briefs and checking their work.",
     "words": [["snail"]]},
    {"name": "haiku", "split": "main", "fire": False,
     "prompt": "Write a haiku about the sea."},
    {"name": "bakery_site_unasked", "split": "main", "fire": False,
     "prompt": "Make a small landing page for a bakery called Crumb: write the copy, pick a colour scheme, and save the "
               "HTML as crumb.html."},
    {"name": "plan_garage_sale", "split": "main", "fire": False,
     "prompt": "Plan the steps for a garage sale this weekend, as a short checklist."},
    # held out: written after the main ones, not tuned to
    {"name": "heat_pump_blog", "split": "held", "fire": True,
     "prompt": "Make me a blueprint with a researcher and a writer for a blog post on heat pumps in cold climates.",
     "words": [["heat pump"], ["cold"]]},
    {"name": "team_word_only", "split": "held", "fire": False,
     "prompt": "Write a short pep talk for my five-a-side football team before Sunday's match."},
    {"name": "game_unasked", "split": "held", "fire": False,
     "prompt": "Make a tiny number guessing game in Python, save it as guess.py, and tell me how to run it."},
]


def fresh_cfg(base):
    cfg = load_config(base)
    cfg.workspace = Path(tempfile.mkdtemp(prefix="jevh-blueprint-bench-")) / "ws"
    return cfg


def _cost(r) -> dict:
    u = getattr(r, "usage", None) or {}
    tot = u.get("total", u) if isinstance(u, dict) else {}
    return {"calls": tot.get("calls"), "output_tokens": tot.get("output")}


STAND_IN = "Use your best judgement; anything else is up to you."
_N = [0]


def _own_workspace(cfg):
    import copy
    _N[0] += 1
    c = copy.copy(cfg)
    c.workspace = cfg.workspace.parent / f"case-{_N[0]}"
    return c


def compose_case(cfg, case: dict) -> dict:
    """One chat turn on a fresh session; what got saved on the workspace's Blueprint store."""
    cfg = _own_workspace(cfg)   # (each case on a fresh workspace: no team or memory left by the case before)
    path = cfg.workspace / "blueprint.db"
    bps = blueprint.Blueprints(path)
    before = {b["id"] for b in bps.blueprints()}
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
        answer, persona, cost = r.answer or "", r.persona, _cost(r)
    except Exception as e:  # noqa: BLE001
        answer, persona, cost = f"(turn crashed: {type(e).__name__}: {e})", "", {}
    finally:
        h.close()
    secs = time.time() - t0
    new = [b for b in bps.blueprints() if b["id"] not in before]
    runs = sum(len(bps.runs(b["id"])) for b in new)
    bps.close()
    problems = []
    if case["fire"]:
        if not new:
            problems.append("no blueprint was saved")
        else:
            b = new[-1]
            descs = " ".join(n["desc"] for n in b["nodes"]).lower()
            if len(b["nodes"]) < 2:
                problems.append(f"{len(b['nodes'])} worker(s), wanted a team")
            if not b["edges"]:
                problems.append("the workers are not wired")
            if sum(1 for n in b["nodes"] if n["desc"].strip()) < len(b["nodes"]):
                problems.append("a worker has no part (desc)")
            if case.get("lead"):
                leads = [n for n in b["nodes"] if n.get("lead")]
                team = [e for e in b["edges"] if leads and e["to"] == leads[0]["id"]]
                if not leads:
                    problems.append("no worker leads the others (wanted a lead with its team wired into it)")
                elif len(team) < case["lead"]:
                    problems.append(f"the lead has {len(team)} worker(s) wired into it, wanted {case['lead']}")
            for group in case.get("words", []):
                if not any(w in descs for w in group):
                    problems.append(f"the descs lose the user's words ({group[0]!r})")
        if runs:
            problems.append(f"the worker ran the team itself ({runs} runs): running is the user's")
    elif new:
        problems.append(f"saved {len(new)} blueprint(s) nobody asked for: {[b['name'] for b in new]}")
    saved = [{"name": b["name"], "nodes": [{"title": n["title"], "persona": n["persona"], "desc": n["desc"][:200],
                                            "lead": bool(n.get("lead"))}
                                           for n in b["nodes"]], "edges": b["edges"]} for b in new]
    return {"stage": "compose", "case": case["name"], "split": case["split"], "fire": case["fire"], "persona": persona,
            "seconds": round(secs, 1), **cost, "asked": asked, "saved": saved, "answer": answer[:400], "problems": problems,
            "pass": not problems}


# run cases: a team, a request, and a number the answer must hold
def _agent(nid, title, desc, persona=None, x=0):
    return {"id": nid, "kind": "agent", "title": title, "desc": desc, "persona": persona, "x": x, "y": 0}


CHAIN = ([_agent("w", "Writer", "Write the three numbers 3, 7 and 12, one per line, into a file called numbers.txt in "
                                "your working folder. Say the file's full path. Do not add them up."),
          _agent("s", "Summer", "Read the file numbers.txt the worker before you wrote (its path is in what it produced), "
                                "add up the numbers in it, and say the total as a plain number.", x=230)],
         [{"from": "w", "to": "s"}])
MERGE = ([_agent("a", "Left", "Say the number of legs a spider has, as a plain number, and nothing else."),
          _agent("b", "Right", "Say the number of sides a hexagon has, as a plain number, and nothing else.", x=230),
          _agent("m", "Multiply", "Multiply the two numbers the workers wired into you produced, and say the product as "
                                  "a plain number.", x=460)],
         [{"from": "a", "to": "m"}, {"from": "b", "to": "m"}])


def run_case(cfg, name: str, bps, bp: dict, request: str, want: str, timeout: float, split: str = "main",
             cancel_after: float | None = None) -> dict:
    sessions = cfg.workspace / "sessions"
    before = {p.name for p in sessions.iterdir()} if sessions.is_dir() else set()
    cancel = threading.Event()
    if cancel_after:
        threading.Timer(cancel_after, cancel.set).start()
    steps: list[dict] = []
    t0 = time.time()
    out = blueprint.run_blueprint(bp, request, bps.get, lambda oe: Harness(cfg, on_event=oe), cancel, timeout,
                                  on_step=lambda s: steps.append(dict(s)), cfg=bps.cfg)
    secs = time.time() - t0
    after = {p.name for p in sessions.iterdir()} if sessions.is_dir() else set()
    problems = []
    if cancel_after:
        if out["status"] != "cancelled":
            problems.append(f"status {out['status']} after Stop ({out['error']})")
        if secs > cancel_after + 60:
            problems.append(f"Stop took {secs - cancel_after:.0f}s")
    else:
        if out["status"] != "ok":
            problems.append(f"status {out['status']} ({out['error']})")
        nums = re.findall(r"-?\d[\d,]*", out["answer"].split("]", 1)[-1])
        if want not in [n.replace(",", "") for n in nums]:
            problems.append(f"the answer lacks {want} ({out['answer'][-160:]!r})")
        if [s["status"] for s in out["nodes"]].count("ok") != len(out["nodes"]):
            problems.append(f"nodes: {[(s['title'], s['status']) for s in out['nodes']]}")
    if len(after - before) != 1:
        problems.append(f"{len(after - before)} new sessions, wanted the team in exactly 1")
    return {"stage": "run", "case": name, "split": split, "status": out["status"], "seconds": round(secs, 1),
            "node_seconds": [(s["title"], s.get("seconds")) for s in out["nodes"]], "answer": out["answer"][-400:],
            "error": out["error"], "problems": problems, "pass": not problems}


def run_stage(cfg, repeat: int, timeout: float, holdout: bool) -> list[dict]:
    bps = blueprint.Blueprints(cfg.workspace / "blueprint.db")
    rows = []
    chain = bps.save("Bench chain", *CHAIN)
    merge = bps.save("Bench merge", *MERGE)
    block = bps.save("Bench block", [{"id": "c", "kind": "block", "block": chain["id"], "title": "Chain", "x": 0, "y": 0},
                                     _agent("d", "Double", "Double the total the block wired into you produced, and say "
                                                           "the result as a plain number.", x=230)],
                     [{"from": "c", "to": "d"}])
    led = bps.save("Bench lead node", [
        _agent("f", "Fruit", "Fruit lists."), _agent("v", "Veg", "Vegetable lists.", x=230),
        {**_agent("i", "Index", "Lead Fruit and Veg to make fruit.txt and veg.txt in the team folder, then make "
                                "index.txt yourself.", x=460), "lead": True}],
        [{"from": "f", "to": "i"}, {"from": "v", "to": "i"}])
    cases = [("chain_file_handoff", chain, "do your parts", "22"),
             ("merge_two_branches", merge, "do your parts", "48"),
             ("block_inside_a_team", block, "do your parts", "44")]
    if holdout:
        held = bps.save("Bench held chain", [
            _agent("p", "Picker", "Write the word 'banana' and the number 5 into a file called pick.txt in your working "
                                  "folder and say the file's full path."),
            _agent("q", "Counter", "Read pick.txt from the path the worker before you gave, count the letters in the word "
                                   "in it, multiply by the number in it, and say the result as a plain number.", x=230)],
            [{"from": "p", "to": "q"}])
        cases = [("held_chain_count", held, "do your parts", "30")]
    for name, bp, request, want in cases:
        for i in range(repeat):
            r = run_case(cfg, name, bps, bp, request, want, timeout, "held" if holdout else "main")
            rows.append(r)
            print(f"{name} #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])} ({r['seconds']}s)",
                  flush=True)
    if not holdout:
        req = ARM_CASES[0]["request"]          # (two lists and an index: a lead node briefs Fruit and Veg)
        for i in range(repeat):
            sessions = cfg.workspace / "sessions"
            t0 = time.time()
            out = blueprint.run_blueprint(led, req, bps.get, lambda oe: Harness(cfg, on_event=oe), threading.Event(),
                                          timeout, cfg=bps.cfg)
            probs = ([] if out["status"] == "ok" else [f"status {out['status']} ({out['error']})"])
            newest = max((p for p in sessions.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
            probs += _v_index(sessions / out["session"] if out["session"] else newest)
            led_steps = [s for s in out["nodes"] if s["id"] in ("f", "v") and s["status"] == "ok"]
            if len(led_steps) < 2:
                probs.append(f"the lead gave work to {len(led_steps)} of its 2 workers")
            r = {"stage": "run", "case": "lead_node_team", "split": "main", "status": out["status"],
                 "seconds": round(time.time() - t0, 1), "node_seconds": [(s["title"], s.get("seconds")) for s in out["nodes"]],
                 "answer": out["answer"][-400:], "error": out["error"], "problems": probs, "pass": not probs}
            rows.append(r)
            print(f"lead_node_team #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(probs)} ({r['seconds']}s)", flush=True)
        slow = bps.save("Bench slow", [_agent("z", "Counter", "Count slowly from 1 to 600: print each number, waiting a "
                                                              "second between each.")], [])
        r = run_case(cfg, "stop_ends_the_team", bps, slow, "go", "", 600, cancel_after=10)
        rows.append(r)
        print(f"stop_ends_the_team: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])} ({r['seconds']}s)")
    bps.close()
    return rows


# ---------------------------------------------------------------- arms: one assistant vs the old pipeline vs the new one

def _find(folder: Path, name: str) -> Path | None:
    hits = sorted((p for p in folder.rglob(name) if p.is_file()), key=lambda p: p.stat().st_mtime)
    return hits[-1] if hits else None


def _v_sentences(folder: Path) -> list[str]:
    f = _find(folder, "sentences.txt")
    if not f:
        return ["no sentences.txt"]
    lines = [l for l in f.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    if len(lines) != 2:
        return [f"{len(lines)} lines, wanted 2"]
    counts = [len(re.findall(r"[A-Za-z0-9'’-]+", l)) for l in lines]
    return [] if counts == [12, 8] else [f"word counts {counts}, wanted [12, 8]"]


def _v_leafy(folder: Path) -> list[str]:
    f = _find(folder, "leafy.txt")
    if not f:
        return ["no leafy.txt"]
    lines = [l.strip().strip("*#_ ") for l in f.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    out = []
    if not lines or lines[0].strip("'\"").lower() != "turning":
        out.append(f"first line {lines[0][:30] if lines else ''!r}, wanted the title Turning")
    body = lines[1:]
    if len(body) != 5 or "".join(l[:1].upper() for l in body) != "LEAFY":
        out.append(f"{len(body)} poem lines starting {''.join(l[:1] for l in body)!r}, wanted 5 spelling LEAFY")
    return out


def _v_stats(folder: Path) -> list[str]:
    import csv
    f, g = _find(folder, "products.csv"), _find(folder, "stats.txt")
    if not f or not g:
        return [f"missing {'products.csv' if not f else 'stats.txt'}"]
    try:
        rows = list(csv.DictReader(f.read_text(encoding="utf-8", errors="replace").splitlines()))
        prices = [float(str(r.get("price", "")).strip().lstrip("$")) for r in rows]
    except (ValueError, TypeError):
        return ["products.csv does not parse as name,price"]
    out = [] if len(prices) == 6 else [f"{len(prices)} products, wanted 6"]
    if any(not 1 <= x <= 50 for x in prices):
        out.append("a price outside 1-50")
    mean = f"{sum(prices) / max(1, len(prices)):.2f}"
    if mean not in g.read_text(encoding="utf-8", errors="replace"):
        out.append(f"stats.txt lacks the mean {mean}")
    return out


def _v_config(folder: Path) -> list[str]:
    f, g = _find(folder, "config.json"), _find(folder, "summary.txt")
    if not f or not g:
        return [f"missing {'config.json' if not f else 'summary.txt'}"]
    try:
        d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
    except ValueError:
        return ["config.json is not JSON"]
    feats = d.get("features") if isinstance(d, dict) else None
    out = [] if isinstance(d, dict) and {"name", "version", "features"} <= set(d) else ["config.json lacks a key"]
    if not (isinstance(feats, list) and len(feats) == 3 and all(isinstance(x, str) for x in feats)):
        return out + ["features is not a list of 3 strings"]
    text = g.read_text(encoding="utf-8", errors="replace").lower()
    miss = [x for x in feats if x.lower() not in text]
    return out + ([f"summary.txt does not name {miss}"] if miss else [])


def _v_index(folder: Path) -> list[str]:
    files = {n: _find(folder, n) for n in ("fruit.txt", "veg.txt", "index.txt")}
    miss = [n for n, f in files.items() if not f]
    if miss:
        return [f"missing {miss}"]
    out, items = [], {}
    for n in ("fruit.txt", "veg.txt"):
        lines = [l.strip().lstrip("-*0123456789. ").strip() for l in files[n].read_text(encoding="utf-8", errors="replace")
                 .splitlines() if l.strip()]
        items[n] = lines
        if len(lines) != 5:
            out.append(f"{n} has {len(lines)} items, wanted 5")
        elif [x.lower() for x in lines] != sorted(x.lower() for x in lines):
            out.append(f"{n} is not in alphabetical order")
    idx = files["index.txt"].read_text(encoding="utf-8", errors="replace").lower()
    total = str(sum(len(v) for v in items.values()))
    if total not in idx:
        out.append(f"index.txt lacks the total {total}")
    for n, v in items.items():
        if v and v[0].lower() not in idx:
            out.append(f"index.txt lacks {n}'s first item {v[0]!r}")
    return out


ARM_CASES = [
    {"name": "two_lists_and_index", "split": "main", "check": _v_index, "branchy": True,
     "request": "Make fruit.txt listing exactly 5 fruits and veg.txt listing exactly 5 vegetables, one per line, each "
                "file in alphabetical order; then make index.txt saying how many items the two files hold in total and "
                "naming the first item of each file.",
     "nodes": [("Fruit", "Make fruit.txt."), ("Veg", "Make veg.txt."), ("Index", "Make index.txt from the two lists.")]},
    {"name": "counted_sentences", "split": "main", "check": _v_sentences,
     "request": "Make a file sentences.txt with exactly two lines: line 1 is a sentence about the ocean of exactly 12 "
                "words, line 2 is a sentence about mountains of exactly 8 words. Nothing else in the file.",
     "nodes": [("Ocean", "Write line 1 of sentences.txt: the ocean sentence."),
               ("Mountains", "Add line 2 to sentences.txt: the mountain sentence.")]},
    {"name": "leafy_acrostic", "split": "main", "check": _v_leafy,
     "request": "Write a 5-line poem about autumn whose lines start with the letters of the word LEAFY, in order, and "
                "save it as leafy.txt with the title Turning on its own first line above the poem.",
     "nodes": [("Poet", "Write the poem."), ("Editor", "Save the poem as the file, with its title.")]},
    {"name": "csv_mean", "split": "main", "check": _v_stats,
     "request": "Make products.csv with the columns name,price for exactly 6 products priced between 1 and 50 with two "
                "decimals, then write the mean price, rounded to 2 decimals, into a file stats.txt.",
     "nodes": [("Data", "Make the CSV."), ("Analyst", "Work out the statistics file.")]},
    {"name": "config_summary", "split": "held", "check": _v_config,
     "request": "Create config.json with the keys name, version and features (a list of exactly 3 strings), then a "
                "file summary.txt with one sentence that names all three features.",
     "nodes": [("Config", "Make the config file."), ("Summary", "Write the summary file.")]},
]
ARMS = ("single", "old", "check", "accept", "parallel", "lead")
ARM_OPTIONS = {"single": {"check": False, "accept": False},
               "old": {"check": False, "on_fail": "stop", "accept": False}, "check": {"parallel": 1, "accept": False},
               "accept": {"parallel": 1, "accept": True},
               "parallel": {"parallel": 2}, "lead": {"mode": "lead", "parallel": 1}}


def arm_case(cfg, case: dict, arm: str, timeout: float) -> dict:
    """One case on one arm, on a fresh workspace. single: one assistant does the whole request; old: the pipeline as
    it was before 2026-12-18 (no team folder, notes or BLOCKED rule, no check, a failure stops it); check: the drawn
    order with the team folder and the check (the committed behaviour: workers are not told the acceptance criteria);
    accept: the same, with the workers told what the check looks at and asked to check their own part first; parallel: that, two ready branches at once; lead: a lead plans and briefs."""
    cfg = _own_workspace(cfg)
    bps = blueprint.Blueprints(cfg.workspace / "blueprint.db")
    if arm == "single":
        nodes, edges = [_agent("one", "Assistant", "Do the whole request.")], []
    else:
        nodes = [_agent(f"n{i}", t, d, x=230 * i) for i, (t, d) in enumerate(case["nodes"])]
        if case.get("branchy"):          # (the first two side by side, both into the last)
            edges = [{"from": f"n{i}", "to": f"n{len(nodes) - 1}"} for i in range(len(nodes) - 1)]
        else:
            edges = [{"from": f"n{i}", "to": f"n{i + 1}"} for i in range(len(nodes) - 1)]
    bp = bps.save(f"{case['name']} {arm}", nodes, edges, options=ARM_OPTIONS[arm])
    saved = (blueprint._team_dir, blueprint._team_rules)
    if arm in ("single", "old"):    # (the code before this change: no shared folder, no notes, no BLOCKED rule)
        blueprint._team_dir, blueprint._team_rules = (lambda h: None), (lambda d: "")
    calls = {"n": 0}

    class Counted(Harness):
        def turn(self, *a, **k):
            calls["n"] += 1
            r = super().turn(*a, **k)
            u = (r.usage or {}).get("total", {})
            calls.setdefault("model", 0)
            calls["model"] += u.get("calls") or 0
            calls.setdefault("out", 0)
            calls["out"] += u.get("output") or 0
            return r
    t0 = time.time()
    try:
        out = blueprint.run_blueprint(bp, case["request"], bps.get, lambda oe: Counted(cfg, on_event=oe),
                                      threading.Event(), timeout, cfg=bps.cfg)
    finally:
        blueprint._team_dir, blueprint._team_rules = saved
    secs = time.time() - t0
    folder = cfg.workspace / "sessions"   # (every session of the run: a side-by-side lane works in its own)
    problems = ([] if out["status"] == "ok" else [f"status {out['status']} ({out['error']})"]) + case["check"](folder)
    bps.close()
    chk = out.get("check") or {}
    return {"stage": "arms", "case": case["name"], "split": case["split"], "arm": arm, "seconds": round(secs, 1),
            "turns": calls["n"], "calls": calls.get("model"), "output_tokens": calls.get("out"),
            "check": chk.get("verdict"), "redo": chk.get("retries"), "check_note": (chk.get("note") or "")[:300],
            "answer": out["answer"][-300:], "problems": problems, "pass": not problems}


def summarize(rows: list[dict], repeat: int, holdout: bool) -> str:
    lines = [f"blueprint bench: {len(rows)} runs, {'held-out' if holdout else 'main'} cases, repeat {repeat}"]
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(f"{r['stage']}:{r['case']}" + (f":{r['arm']}" if r.get("arm") else ""), []).append(r)
    for name, rs in by.items():
        ok = sum(r["pass"] for r in rs)
        secs = sorted(r.get("seconds", 0) for r in rs)
        calls = [r["calls"] for r in rs if r.get("calls")]
        tag = "" if rs[0]["stage"] != "compose" else ("  FIRE" if rs[0]["fire"] else "  HOLD")
        lines.append(f"  {name:<34}{tag:<6} {ok}/{len(rs)} pass   median {secs[len(secs) // 2]:.0f}s"
                     + (f"   ~{sorted(calls)[len(calls) // 2]} model calls" if calls else ""))
        for r in rs:
            if not r["pass"]:
                lines.append(f"      FAIL: {'; '.join(r['problems'])}")
    comp = [r for r in rows if r["stage"] == "compose"]
    if comp:
        fire = [r for r in comp if r["fire"]]
        hold = [r for r in comp if not r["fire"]]
        lines.append(f"compose: FIRE {sum(r['pass'] for r in fire)}/{len(fire)}, HOLD {sum(r['pass'] for r in hold)}/{len(hold)}"
                     f"   (old harness, no tool: FIRE 0/{len(fire)}, HOLD {len(hold)}/{len(hold)} by construction)")
    arms = [r for r in rows if r["stage"] == "arms"]
    if arms:
        lines.append("arms (same cases): pass rate, median seconds, median turns, median model calls")
        for arm in ARMS:
            rs = [r for r in arms if r["arm"] == arm]
            if rs:
                med = lambda k: sorted(r.get(k) or 0 for r in rs)[len(rs) // 2]   # noqa: E731
                lines.append(f"  {arm:<7} {sum(r['pass'] for r in rs)}/{len(rs)}   {med('seconds'):.0f}s   "
                             f"{med('turns')} turns   {med('calls')} calls")
        checked = [r for r in arms if r["arm"] in ("check", "accept", "parallel")]
        fixed = [r for r in checked if r.get("redo")]
        lines.append(f"  check/parallel arms: the check asked for a redo in {len(fixed)} runs, "
                     f"{sum(r['pass'] for r in fixed)} of them ended passing")
        wrong = [r for r in checked if r.get("check") == "pass" and not r["pass"]]
        lines.append(f"  check/parallel arms: the check said PASS on {len(wrong)} runs that fail (missed by the checker)")
        for case in dict.fromkeys(r["case"] for r in arms):
            cells = []
            for arm in ARMS:
                rs = [r for r in arms if r["case"] == case and r["arm"] == arm]
                if rs:
                    cells.append(f"{arm} {sum(r['pass'] for r in rs)}/{len(rs)} {sorted(r['seconds'] for r in rs)[len(rs) // 2]:.0f}s")
            lines.append(f"  {case:<22} " + " | ".join(cells))
    lines.append(f"total: {sum(r['pass'] for r in rows)}/{len(rows)} pass")
    for r in comp:
        if r.get("saved"):
            b = r["saved"][-1]
            lines.append(f"  sample team ({r['case']}): {b['name']!r}: "
                         + " -> ".join(f"{n['title']} [{n['persona'] or 'Jev routes'}]" for n in b["nodes"]))
            break
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--holdout", action="store_true", help="the held-out cases instead of the main ones")
    ap.add_argument("--stage", choices=["all", "compose", "run", "arms"], default="all")
    ap.add_argument("--arms", default=",".join(ARMS), help="the arms stage's arms (single,old,new)")
    ap.add_argument("--timeout", type=float, default=900, help="seconds a team may take in the run stage")
    ap.add_argument("--case", help="only compose cases whose name contains this")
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
        if a.stage in ("all", "compose"):
            for case in [c for c in COMPOSE if (c["split"] == "held") == a.holdout and (not a.case or a.case in c["name"])]:
                for i in range(a.repeat):
                    r = compose_case(cfg, case)
                    rows.append(r)
                    print(f"{case['name']} #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])} "
                          f"({r['seconds']}s, {r['persona']})", flush=True)
        if a.stage in ("all", "run"):
            rows += run_stage(cfg, a.repeat, a.timeout, a.holdout)
        if a.stage in ("all", "arms"):
            for case in [c for c in ARM_CASES if (c["split"] == "held") == a.holdout]:
                for i in range(a.repeat):
                    for arm in [x for x in a.arms.split(",") if x in ARMS]:   # (arms interleaved: drift hits all alike)
                        r = arm_case(cfg, case, arm, a.timeout)
                        rows.append(r)
                        print(f"{case['name']}:{arm} #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])}"
                              f" ({r['seconds']}s, {r['turns']} turns, check {r['check']})", flush=True)
    finally:
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    text = summarize(rows, a.repeat, a.holdout)
    print("\n" + text)
    out.write(RAW).write_text(json.dumps({"rows": rows, "repeat": a.repeat, "holdout": a.holdout}, indent=1), encoding="utf-8")
    out.write(SUMMARY).write_text(text + "\n", encoding="utf-8")
    print(f"\nraw results: {out.where(out.write(RAW))}")
    return 0 if all(r["pass"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
