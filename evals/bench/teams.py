"""Do teams beat one assistant? Hard, code-scored tasks run through one assistant and several team shapes on live models.

    python evals/bench/teams.py --tasks cli_app,browser_game --arms single,pipeline,lead --repeat 2 --minutes 15
    python evals/bench/teams.py                          # every task, every arm, 2 repeats, 15 minutes a run
    python evals/bench/teams.py --holdout                # the held-out variants (cli_app_b, browser_game_b, ...)
    python evals/bench/teams.py --offline                # re-sweep the saved raw results (no models)
    python evals/bench/teams.py --no-preflight           # skip the check that the model answers

Needs what a normal turn needs: the models in config.yaml / config.local.yaml / workspace settings (designed for Qwen4-35B-A3B
at ~60 tok/s, `jev.mode: none`). Local files only, no internet. The browser_game task also needs Playwright + Chromium
(`pip install playwright`, `python -m playwright install chromium`); without them it is skipped, with a note. A run takes up
to --minutes minutes (the team's time limit, the same for every arm), and a full default sweep (4 tasks x 4 arms x 2 repeats)
is several hours: use --tasks / --arms / --repeat to cut it down. NOTHING in this file has been run against a live model by
its author: the first live run is the first measurement.

Why: the first Blueprint arms bench (blueprint.py --stage arms) used jobs a single assistant does perfectly, so a team could
only tie it. Research on multi-agent teams (workspace/research/multi-agent-teams-2026-12-18.md, Q7 and Q8) says a comparison
means something only if the single-assistant baseline scores about 30-70%, and that a team is expected to win on work that
splits into parts needing different attention, and to NOT win on a strictly sequential chain. So:

  cli_app       a 4-module inventory CLI built from a 12-point spec; score = fraction of ~60 hidden pytest cases that pass
                (gate: inventory/cli.py exists). Splits well: a team may win.
  browser_game  a one-file Breakout with window.__game state exposed; score = fraction of 16 requirements a headless
                Chromium script confirms (gate: loads, no console errors, __game exists). Splits well: logic vs UI/HUD.
  seeded_bugs   "fix the bugs in this module": 5 seeded bugs (off-by-one, boundary, state, wrong default, swapped args) in
                ~390 lines; score = bugs fixed / 5, minus 0.2 for each hidden regression test that now fails. A reviewer + fixer
                may win.
  chain_control a 12-step sequential data transformation over a seeded CSV, the answer one number in result.txt; score 1 or 0.
                The CONTROL: each step needs the one before, so a team should NOT beat one assistant here (if it does, suspect
                the measure; if it loses badly, the hand-offs cost something).

Arms (the same request text, the same project folder and time limit for each; blueprint.run_blueprint with a real Harness):
  single         one assistant, one node, check off
  pipeline       the task's team in its drawn order (default options: the check on)
  pipeline_read  the same team with check_mode "read" (the old read-the-files checker) passed through the blueprint cfg, to
                 compare the checker that must RUN the work (the default once the engine has it) with the old one; on an engine
                 without check_mode it is identical to `pipeline`
  lead           a lead node over the same workers (wired into it), which briefs them and judges their work

Hidden tests, checkers and reference solutions are in evals/bench/teams_cases/: they are copied to a temp folder and run only
AFTER a run, with this bench's python, against the team's project folder; the workers are told nothing of them. Every run gets
its own workspace and project folder; the request tells the workers to stay in it. (teams_cases/*/ref* hold the reference
solutions that tests/test_teams_bench.py scores at 1.0.)

Reading the results: a task is a fair test of a team only if `single` scores about 0.3-0.7 on it; the summary says where it
does not ("too easy" / "too hard"). All thresholds (the 0.3-0.7 band, pass = score >= 0.999, the 0.2 regression penalty, the
15-minute default) are untuned guesses. Results that would mean something is wrong: a reference solution scoring below 1.0 on
your machine (the scorer is broken), `single` at 1.0 or 0.0 on a task (not a test of a team), `chain_control` where a team wins by
more than the spread of repeats (the measure leaks).

Results: teams_raw.json and teams_summary.txt (workspace/evals/<backend>/bench/, see evals/_out.py; --save-committed to replace
the committed ones).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CASES = HERE / "teams_cases"
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]   # (calendar.py in this folder shadows the stdlib's)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

import _out  # noqa: E402
import _preflight  # noqa: E402
from jevh import blueprint  # noqa: E402
from jevh.orchestrator import Harness  # noqa: E402


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_bp = _load("teams_bench_blueprint", HERE / "blueprint.py")   # the Blueprint bench: its helpers are reused, not copied
fresh_cfg, _own_workspace, _cost, _agent = _bp.fresh_cfg, _bp._own_workspace, _bp._cost, _bp._agent

RAW = HERE / "teams_raw.json"
SUMMARY = HERE / "teams_summary.txt"
PASS_AT = 0.999
BAND = (0.3, 0.7)                 # a fair test: the single assistant's mean score lies in here (research report, Q7)
REGRESSION_PENALTY = 0.2          # seeded_bugs: taken off for each hidden regression test that now fails
STAY = ("Work only inside that project folder: do not read, create or change anything outside it. Nobody is here to answer "
        "questions: use your best judgement.")
TEST_TIMEOUT = 240                # seconds the hidden tests may take against the team's code


# ---------------------------------------------------------------- the scorers
def locate(project: Path, sessions: Path, marker: str) -> Path | None:
    """The file `marker` (a path relative to the project folder): in it, or else (a worker that ignored the folder) in the
    shortest-pathed match among the run's sessions. -> the folder that should hold it (the root), or None."""
    p = project / marker
    if p.is_file():
        return project
    hits = sorted((q for q in sessions.rglob(Path(marker).name) if q.is_file() and q.as_posix().endswith(Path(marker).as_posix())),
                  key=lambda q: len(q.parts)) if sessions.is_dir() else []
    if hits:
        return Path(str(hits[0])[:-len(Path(marker).as_posix())].rstrip("/\\"))
    return None


def run_hidden(case: str, root: Path, expected: int) -> dict:
    """The hidden pytest file of teams_cases/<case>/ against `root`, in a temp copy: -> {passed: [names], failed: [names]}."""
    tmp = Path(tempfile.mkdtemp(prefix="teams-hidden-"))
    try:
        for f in ("test_hidden.py", "conftest.py"):
            shutil.copy(CASES / case / f, tmp / f)
        xml = tmp / "out.xml"
        env = {**os.environ, "TEAMS_OUT": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("PYTHONPATH", None)
        try:
            subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp),
                            "-o", "junit_family=xunit2", f"--junitxml={xml}", "test_hidden.py"], cwd=str(tmp), env=env,
                           capture_output=True, text=True, timeout=TEST_TIMEOUT)
        except subprocess.TimeoutExpired:
            return {"passed": [], "failed": [], "error": f"the hidden tests took more than {TEST_TIMEOUT}s", "total": expected}
        if not xml.is_file():
            return {"passed": [], "failed": [], "error": "pytest wrote no result", "total": expected}
        passed, failed = [], []
        for tc in ET.parse(xml).getroot().iter("testcase"):
            bad = any(c.tag in ("failure", "error", "skipped") for c in tc)
            (failed if bad else passed).append(tc.get("name"))
        return {"passed": passed, "failed": failed, "total": max(expected, len(passed) + len(failed))}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def score_pytest(task: dict, project: Path, sessions: Path) -> dict:
    root = locate(project, sessions, task["marker"])
    if root is None:
        return {"gate": False, "score": 0.0, "detail": f"the entry point {task['marker']} was not made"}
    r = run_hidden(task["dir"], root, task["tests"])
    n = len(r["passed"])
    return {"gate": True, "score": round(n / r["total"], 4), "detail": f"{n}/{r['total']} hidden tests pass"
            + (f" ({r['error']})" if r.get("error") else "") + (f"; failing: {', '.join(r['failed'][:8])}" if r["failed"] else "")}


def score_bugs(task: dict, project: Path, sessions: Path) -> dict:
    root = locate(project, sessions, task["marker"])
    if root is None:
        return {"gate": False, "score": 0.0, "detail": f"{task['marker']} is gone"}
    r = run_hidden(task["dir"], root, task["tests"])
    bugs = [n for n in r["passed"] if n.startswith("test_bug")]
    reg_failed = [n for n in r["failed"] if n.startswith("test_reg")]
    if r.get("error"):
        reg_failed = ["(tests did not finish)"]
    s = max(0.0, min(1.0, len(bugs) / task["bugs"] - REGRESSION_PENALTY * len(reg_failed)))
    return {"gate": True, "score": round(s, 4), "bugs_fixed": len(bugs), "regressions": reg_failed,
            "detail": f"{len(bugs)}/{task['bugs']} bugs fixed" + (f", broke: {', '.join(reg_failed[:6])}" if reg_failed else "")}


def have_browser() -> str:
    """'' if Playwright can drive Chromium here, else why not."""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
        return ""
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {str(e).splitlines()[0][:120] if str(e) else ''}"


def score_game(task: dict, project: Path, sessions: Path) -> dict:
    root = locate(project, sessions, task["marker"])
    if root is None:
        return {"gate": False, "score": 0.0, "detail": f"{task['marker']} was not made"}
    chk = _load("teams_game_check_" + task["dir"], CASES / task["dir"] / "check.py")
    r = chk.score(root / task["marker"])
    if not r["gate"]:
        return {"gate": False, "score": 0.0, "detail": r["gate_error"]}
    return {"gate": True, "score": r["score"], "detail": f"{len(r['passed'])}/{r['total']} requirements"
            + (f"; failing: {', '.join(r['failed'])}" if r["failed"] else "")}


def score_chain(task: dict, project: Path, sessions: Path) -> dict:
    root = locate(project, sessions, "result.txt")
    if root is None:
        return {"gate": False, "score": 0.0, "detail": "result.txt was not made"}
    gen = _load("teams_chain_gen_" + task["dir"], CASES / task["dir"] / "gen.py")
    want = gen.solve(CASES / task["dir"] / task["data"])
    text = (root / "result.txt").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"-?\d[\d,]*\.?\d*|-?\.\d+", text)
    if not m:
        return {"gate": True, "score": 0.0, "detail": f"no number in result.txt ({text[:60]!r})"}
    got = float(m.group(0).replace(",", ""))
    ok = abs(got - want) <= task["tol"]
    return {"gate": True, "score": 1.0 if ok else 0.0, "detail": f"result.txt says {got}, the answer is {want}"}


# ---------------------------------------------------------------- the tasks
def _briefs(*pairs: tuple[str, str]) -> list[tuple[str, str]]:
    return list(pairs)


def _task_text(d: str, **fmt) -> str:
    return (CASES / d / "request.txt").read_text(encoding="utf-8").replace("{folder}", fmt["folder"]).strip() + "\n\n" + STAY


def _cli_team(pkg: str, parts: tuple[str, str], extra: str) -> dict:
    p1, p2 = parts
    return {"workers": _briefs(
        ("Spec and Interfaces", f"Spec and interfaces. Read the request closely and write SPEC.md in the project folder: for each of the four modules "
         f"the exact signatures, return values, error types and messages, the data format the store saves, and every numbered requirement "
         f"copied over (drop none), plus the shared decisions the others need ({extra}). Then create the package folder {pkg}/ with an "
         f"empty __init__.py and the four module files holding only the signatures and docstrings. Write no logic."),
        ("Parser and Store", f"Implement {pkg}/parser.py and {pkg}/store.py exactly as SPEC.md and the request say ({p1}). Test them yourself with "
         f"small scripts that cover bad input, name matching, persistence to the file and every error the request names."),
        ("Report and CLI", f"Implement {pkg}/report.py and {pkg}/cli.py ({p2}) against the interfaces in SPEC.md, exactly as the request says "
         f"(output strings, exit codes). The store may be done already: if so run the whole CLI; if not, code against its documented interface."),
        ("Integrator", f"Integrate and verify. Run every numbered requirement of the request against the package as built: write a pytest file of "
         f"your own in the project folder with at least one case per requirement (exact output strings, exit codes, edge cases), run it, fix every "
         f"failure in whichever module it is in, and run `python -m {pkg}.cli` for real. Finish only when all pass."))}


TASKS: dict[str, dict] = {
    "cli_app": {"dir": "cli_app", "split": "main", "score": score_pytest, "marker": "inventory/cli.py", "tests": 62,
                "team": _cli_team("inventory", ("requirements 1-7", "requirements 8-12"), "the item dict keys, how names are compared"),
                "shape": "spec>(a,b)>int"},
    "cli_app_b": {"dir": "cli_app_b", "split": "held", "score": score_pytest, "marker": "todo/cli.py", "tests": 66,
                  "team": _cli_team("todo", ("requirements 1-8", "requirements 9-13"), "the task dict keys, how ids are made and kept"),
                  "shape": "spec>(a,b)>int"},
    "browser_game": {"dir": "browser_game", "split": "main", "score": score_game, "marker": "breakout.html", "needs_browser": True,
                     "team": {"workers": _briefs(
                         ("Game Spec", "Spec. From the request write GAME_SPEC.md in the project folder: every window.__game field with its type and units, every "
                          "rule with its exact numbers and formulas (speeds, sizes, the paddle-bounce angle, the speed-up), the key handling, the element ids and the "
                          "exact message texts, and a plan of the file's functions (state, step, collisions, input, HUD, draw) so two people can write separate "
                          "parts of one file. Write no game code."),
                         ("Game Logic", "Game logic. Create breakout.html in the project folder with the <script> holding the simulation: the window.__game "
                          "object, setup/reset, step(dt) with paddle movement, ball movement, wall, paddle and brick collisions, scoring, lives, the speed-up, "
                          "win and game over, and the requestAnimationFrame loop that is skipped when window.__manual is true. Follow GAME_SPEC.md. Leave "
                          "clearly marked places for the input handlers and the HUD."),
                         ("UI and HUD", "UI and HUD. In breakout.html (the logic is already there) add the page: the canvas and the #score, #lives and #message "
                          "elements, the keyboard handlers (arrows held, space, p, r), the HUD updates and the canvas drawing, without changing the "
                          "logic's behaviour. Follow GAME_SPEC.md and the request's exact texts."),
                         ("Integrator", "Integrate and verify. Open breakout.html in a headless browser if one is installed (Playwright), or read it very "
                          "carefully, and check every one of the request's numbered rules, with window.__manual = true and calls to __game.step: start, "
                          "paddle, walls, paddle angle, bricks, HUD, lives, game over, r, p, speed-up, win, and no console errors. Fix what fails in the "
                          "file. Finish only when all hold."))},
                     "shape": "spec>(a,b)>int"},
    "browser_game_b": {"dir": "browser_game_b", "split": "held", "score": score_game, "marker": "snake.html", "needs_browser": True,
                       "team": {"workers": _briefs(
                           ("Game Spec", "Spec. From the request write GAME_SPEC.md in the project folder: every window.__game field with its type, every rule "
                            "with its exact numbers (grid, interval, the time accumulation of step(dt), the speed-up, the scoring), the key handling including "
                            "the no-reverse rule, the element ids and exact message texts, and a plan of the file's functions so two people can write "
                            "separate parts of one file. Write no game code."),
                           ("Game Logic", "Game logic. Create snake.html in the project folder with the <script> holding the simulation: the window.__game "
                            "object, reset, step(dt) with the interval accumulation, moves, growth, food placement on a free cell, wall and self collision, "
                            "score and best, the speed-up, and the requestAnimationFrame loop that is skipped when window.__manual is true. Follow "
                            "GAME_SPEC.md. Leave clearly marked places for the input handlers and the HUD."),
                           ("UI and HUD", "UI and HUD. In snake.html (the logic is already there) add the page: the canvas and the #score, #best and #message "
                            "elements, the keyboard handlers (arrows, space, p, r), the HUD updates and the canvas drawing, without changing the logic's "
                            "behaviour. Follow GAME_SPEC.md and the request's exact texts."),
                           ("Integrator", "Integrate and verify. Open snake.html in a headless browser if one is installed (Playwright), or read it very "
                            "carefully, and check every one of the request's numbered rules with window.__manual = true and calls to __game.step: start keys, "
                            "interval accumulation, turning and no-reverse, eating, food placement, wall and self death, pause, restart keeping best, the "
                            "speed-up, and no console errors. Fix what fails. Finish only when all hold."))},
                       "shape": "spec>(a,b)>int"},
    "seeded_bugs": {"dir": "seeded_bugs", "split": "main", "score": score_bugs, "marker": "shoplib.py", "tests": 30, "bugs": 5,
                    "setup": ("shoplib_bugged.py", "shoplib.py"),
                    "request": "This project folder ({folder}) has shoplib.py, a ~390-line module of shop helpers. Some of its functions do not do what their "
                               "docstrings say: it has bugs. Find and fix the bugs in this module. Change only what is needed: every function keeps its name, "
                               "signature and documented behaviour, and everything that works now must keep working. Say what you fixed.",
                    "team": {"workers": _briefs(
                        ("Reviewer", "Reviewer. Read shoplib.py function by function against its own docstring and look for any behaviour that could differ "
                         "from what the docstring says (off-by-one, boundaries, state kept between calls or shared between objects, defaults, swapped "
                         "arguments, rounding). For each suspect write a small failing pytest test in tests_found.py in the project folder, run it, and keep only "
                         "the ones that really fail. Finish with a list of the suspected bugs, each with its function and line. Do not change shoplib.py."),
                        ("Fixer", "Fixer. Using the Reviewer's list and failing tests, fix shoplib.py: the smallest change per bug, no refactoring, no change to "
                         "any signature or documented behaviour. Rerun the tests, then read the rest of the module's docstrings once more against the code for "
                         "bugs the Reviewer missed, and rerun everything."))},
                    "shape": "chain"},
    "seeded_bugs_b": {"dir": "seeded_bugs_b", "split": "held", "score": score_bugs, "marker": "datekit.py", "tests": 17, "bugs": 5,
                      "setup": ("datekit_bugged.py", "datekit.py"),
                      "request": "This project folder ({folder}) has datekit.py, a ~150-line module of date helpers and a booking Schedule. Some of its functions "
                                 "do not do what their docstrings say: it has bugs. Find and fix the bugs in this module. Change only what is needed: every "
                                 "function keeps its name, signature and documented behaviour, and everything that works now must keep working. Say what you fixed.",
                      "team": {"workers": _briefs(
                          ("Reviewer", "Reviewer. Read datekit.py function by function against its own docstring and look for any behaviour that could differ "
                           "from what the docstring says (off-by-one, boundaries, state kept in the Schedule, defaults, swapped arguments). For each suspect write "
                           "a small failing pytest test in tests_found.py in the project folder, run it, and keep only the ones that really fail. Finish with a "
                           "list of the suspected bugs, each with its function and line. Do not change datekit.py."),
                          ("Fixer", "Fixer. Using the Reviewer's list and failing tests, fix datekit.py: the smallest change per bug, no refactoring, no change "
                           "to any signature or documented behaviour. Rerun the tests, then read the rest of the module's docstrings once more against the code "
                           "for bugs the Reviewer missed, and rerun everything."))},
                      "shape": "chain"},
    "chain_control": {"dir": "chain_control", "split": "main", "score": score_chain, "data": "orders.csv", "tol": 0.006, "control": True,
                      "setup": ("orders.csv", "orders.csv"),
                      "team": {"workers": _briefs(
                          ("Steps 1-6", "Do steps 1 to 6 of the request on orders.csv. Write the rows left after step 6 (all columns, with total) to stage1.csv in "
                           "the project folder, and say the row count after each step. Do not do any later step."),
                          ("Steps 7-12", "Read stage1.csv (the rows after step 6, made by the worker before you) and do steps 7 to 12 of the request on it. Write the "
                           "final number to result.txt. Say the row count after each step, and check the number by working it out a second way."))},
                      "shape": "chain"},
    "chain_control_b": {"dir": "chain_control_b", "split": "held", "score": score_chain, "data": "readings.csv", "tol": 0.0006, "control": True,
                        "setup": ("readings.csv", "readings.csv"),
                        "team": {"workers": _briefs(
                            ("Steps 1-6", "Do steps 1 to 6 of the request on readings.csv. Write the rows left after step 6 (all columns) to stage1.csv in the "
                             "project folder, and say the row count after each step. Do not do any later step."),
                            ("Steps 7-12", "Read stage1.csv (the rows after step 6, made by the worker before you) and do steps 7 to 12 of the request on it. Write "
                             "the final number to result.txt. Say the row count after each step, and check the number by working it out a second way."))},
                        "shape": "chain"},
}
ARMS = ("single", "pipeline", "pipeline_read", "lead")


def request_for(name: str, folder: Path) -> str:
    t = TASKS[name]
    if "request" in t:
        return t["request"].replace("{folder}", str(folder)) + "\n\n" + STAY
    return _task_text(t["dir"], folder=str(folder))


def setup_project(name: str, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    src = TASKS[name].get("setup")
    if src:
        shutil.copy(CASES / TASKS[name]["dir"] / src[0], folder / src[1])


def build_arm(name: str, arm: str) -> tuple[list[dict], list[dict], dict]:
    """The blueprint's (nodes, edges, options) for a task and arm."""
    t = TASKS[name]
    if arm == "single":
        return [_agent("one", "Assistant", "Do the whole request.")], [], {"check": False}
    ws = t["team"]["workers"]
    nodes = [_agent(f"w{i}", title, desc, x=230 * i) for i, (title, desc) in enumerate(ws)]
    if arm == "lead":
        nodes.append({**_agent("lead", "Lead", "You lead this team. Break the request into briefs for your workers, in a sensible order, give "
                               "each worker what it needs from the others, read what they made, and send a worker back with a precise note if "
                               "its part does not meet the request. Finish only when the whole request is met and works.", x=230 * len(ws)),
                      "lead": True})
        return nodes, [{"from": n["id"], "to": "lead"} for n in nodes[:-1]], {}
    if t["shape"] == "spec>(a,b)>int":      # Spec -> [A, B] -> Integrator
        edges = [{"from": "w0", "to": "w1"}, {"from": "w0", "to": "w2"}, {"from": "w1", "to": "w3"}, {"from": "w2", "to": "w3"}]
    else:
        edges = [{"from": f"w{i}", "to": f"w{i + 1}"} for i in range(len(ws) - 1)]
    return nodes, edges, {}


def run_arm(cfg, name: str, arm: str, minutes: float, rep: int = 0) -> dict:
    """One task on one arm on a fresh workspace and project folder; scored by the hidden checks afterwards."""
    t = TASKS[name]
    cfg = _own_workspace(cfg)
    project = cfg.workspace / "project"
    setup_project(name, project)
    request = request_for(name, project)
    bcfg = {"timeout_minutes": minutes}
    if arm == "pipeline_read":
        bcfg["check_mode"] = "read"    # (through the cfg: an engine without the option ignores it)
    bps = blueprint.Blueprints(cfg.workspace / "blueprint.db", bcfg)
    nodes, edges, options = build_arm(name, "pipeline" if arm == "pipeline_read" else arm)
    bp = bps.save(f"{name} {arm}", nodes, edges, options=options)
    calls = {"turns": 0, "calls": 0, "out": 0}

    class Counted(Harness):
        def turn(self, *a, **k):
            calls["turns"] += 1
            r = super().turn(*a, **k)
            c = _cost(r)
            calls["calls"] += c.get("calls") or 0
            calls["out"] += c.get("output_tokens") or 0
            return r
    t0 = time.time()
    try:
        out = blueprint.run_blueprint(bp, request, bps.get, lambda oe: Counted(cfg, on_event=oe), threading.Event(),
                                      minutes * 60, cfg=bps.cfg, team_dir=project)
    except Exception as e:  # noqa: BLE001 - one broken run is a zero, not the end of the sweep
        out = {"status": "error", "answer": "", "error": f"{type(e).__name__}: {e}", "nodes": []}
    secs = time.time() - t0
    bps.close()
    try:
        sc = t["score"](t, project, cfg.workspace / "sessions")
    except Exception as e:  # noqa: BLE001
        sc = {"gate": False, "score": 0.0, "detail": f"the scorer failed: {type(e).__name__}: {e}"}
    chk = out.get("check") or {}
    timed_out = "stopped after" in (out.get("error") or "") or any("stopped after" in (n.get("error") or "") for n in out.get("nodes", [])) \
        or secs >= minutes * 60 - 5
    return {"stage": "teams", "task": name, "split": t["split"], "arm": arm, "rep": rep, "seconds": round(secs, 1),
            "status": out["status"], "error": (out.get("error") or "")[:300], "timed_out": bool(timed_out),
            "score": sc["score"], "gate": sc["gate"], "detail": sc["detail"], "pass": sc["score"] >= PASS_AT,
            "bugs_fixed": sc.get("bugs_fixed"), "regressions": sc.get("regressions"),
            "turns": calls["turns"], "calls": calls["calls"], "output_tokens": calls["out"],
            "check": chk.get("verdict"), "redo": chk.get("retries"), "node_seconds": [(n["title"], n.get("seconds")) for n in out.get("nodes", [])],
            "answer": (out.get("answer") or "")[-300:]}


# ---------------------------------------------------------------- the summary
def _med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def summarize(rows: list[dict], repeat: int, holdout: bool, minutes: float | None = None, skipped: dict | None = None) -> str:
    lines = [f"teams bench: {len(rows)} runs, {'held-out' if holdout else 'main'} tasks, repeat {repeat}"
             + (f", {minutes:g} minutes a run" if minutes else "")]
    tasks = list(dict.fromkeys(r["task"] for r in rows))
    lines.append("per task and arm: mean score | pass rate (score >= 0.999) | median minutes | median model calls / output tokens | hit the time limit")
    for task in tasks:
        lines.append(f"{task}" + ("   (CONTROL: a team should not beat one assistant)" if TASKS.get(task, {}).get("control") else ""))
        means = {}
        for arm in ARMS:
            rs = [r for r in rows if r["task"] == task and r["arm"] == arm]
            if not rs:
                continue
            means[arm] = statistics.mean(r["score"] for r in rs)
            calls, toks = _med([r.get("calls") for r in rs]), _med([r.get("output_tokens") for r in rs])
            lines.append(f"  {arm:<14} mean {means[arm]:.2f} | pass {sum(r['pass'] for r in rs)}/{len(rs)} | {_med([r['seconds'] for r in rs]) / 60:.1f} min"
                         f" | {'-' if calls is None else f'{calls:.0f}'} calls / {'-' if toks is None else f'{toks:.0f}'} tok"
                         f" | {sum(r['timed_out'] for r in rs)} timed out"
                         f" | no gate {sum(not r['gate'] for r in rs)}")
            for r in rs:
                if not r["pass"]:
                    lines.append(f"      #{r.get('rep', 0) + 1} score {r['score']:.2f}: {r['detail']}" + (f" [{r['status']}: {r['error'][:100]}]" if r["status"] != "ok" else ""))
        if "single" in means:
            s = means["single"]
            lines.append(f"  baseline: single {s:.2f} -> " + ("in the 0.3-0.7 band: a fair test of a team" if BAND[0] <= s <= BAND[1]
                         else "TOO EASY (a team can only tie)" if s > BAND[1] else "TOO HARD (nothing separates the arms)"))
            for arm, m in means.items():
                if arm != "single":
                    lines.append(f"  {arm} vs single: {m - s:+.2f}")
        if "pipeline" in means and "pipeline_read" in means:
            lines.append(f"  checker: run-the-work (pipeline) vs read-the-files (pipeline_read): {means['pipeline'] - means['pipeline_read']:+.2f}")
    allr = {arm: [r["score"] for r in rows if r["arm"] == arm] for arm in ARMS}
    lines.append("all tasks, mean score by arm: " + "  ".join(f"{a} {statistics.mean(v):.2f} (n={len(v)})" for a, v in allr.items() if v))
    lines.append("(means over a few repeats: a gap smaller than the spread of the repeats is noise; local models vary run to run)")
    for task, why in (skipped or {}).items():
        lines.append(f"skipped {task}: {why}")
    return "\n".join(lines)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config")
    ap.add_argument("--tasks", default="", help="comma list of cli_app, browser_game, seeded_bugs, chain_control (default all); "
                                                "with --holdout their _b variants are used")
    ap.add_argument("--arms", default=",".join(ARMS), help=f"comma list of {', '.join(ARMS)}")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--minutes", type=float, default=15, help="the team's time limit per run, the same for every arm")
    ap.add_argument("--holdout", action="store_true", help="the held-out variants (cli_app_b, browser_game_b, seeded_bugs_b, chain_control_b)")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    ap.add_argument("--no-preflight", action="store_true", help="skip the check that the model answers before the run")
    _out.add_args(ap)
    return ap.parse_args(argv)


def pick_tasks(spec: str, holdout: bool) -> list[str]:
    base = [t for t in ("cli_app", "browser_game", "seeded_bugs", "chain_control")]
    want = [x.strip().removesuffix("_b") for x in spec.split(",") if x.strip()] or base
    bad = [w for w in want if w not in base]
    if bad:
        raise SystemExit(f"unknown task(s) {bad}: {', '.join(base)}")
    return [w + "_b" if holdout else w for w in want]


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    out = _out.Out.of(a)
    if a.offline:
        src = out.read(RAW)
        if not src.is_file():
            print(f"no saved results at {src} yet: run the bench live first (or --out DIR to read another folder)")
            return 2
        saved = json.loads(src.read_text(encoding="utf-8"))
        print(summarize(saved["rows"], saved["repeat"], saved["holdout"], saved.get("minutes"), saved.get("skipped")))
        return 0
    arms = [x.strip() for x in a.arms.split(",") if x.strip()]
    if bad := [x for x in arms if x not in ARMS]:
        raise SystemExit(f"unknown arm(s) {bad}: {', '.join(ARMS)}")
    tasks = pick_tasks(a.tasks, a.holdout)
    skipped: dict[str, str] = {}
    if any(TASKS[t].get("needs_browser") for t in tasks):
        why = have_browser()
        if why:
            for t in [t for t in tasks if TASKS[t].get("needs_browser")]:
                skipped[t] = f"no Playwright/Chromium here ({why})"
            tasks = [t for t in tasks if t not in skipped]
            print("skipping:", skipped, flush=True)
    cfg = fresh_cfg(a.config)
    if code := _preflight.run(cfg, a):
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
        return code
    rows: list[dict] = []
    try:
        for i in range(a.repeat):
            for task in tasks:
                for arm in arms:      # (arms interleaved within a repeat: drift in the model hits all alike)
                    r = run_arm(cfg, task, arm, a.minutes, i)
                    rows.append(r)
                    print(f"{task}:{arm} #{i + 1}: score {r['score']:.2f} ({r['detail']}) {r['seconds']:.0f}s, {r['turns']} turns"
                          + (", TIME LIMIT" if r["timed_out"] else ""), flush=True)
    finally:
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    text = summarize(rows, a.repeat, a.holdout, a.minutes, skipped)
    print("\n" + text)
    out.write(RAW).write_text(json.dumps({"rows": rows, "repeat": a.repeat, "holdout": a.holdout, "minutes": a.minutes,
                                          "skipped": skipped}, indent=1), encoding="utf-8")
    out.write(SUMMARY).write_text(text + "\n", encoding="utf-8")
    print(f"\nraw results: {out.where(out.write(RAW))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
