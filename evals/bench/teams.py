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

THE BUILD SET (--set build, the default; default --minutes 30). The core and hard sets were both done perfectly by one assistant on the first live runs (every task a
checkable, well-specified job in one domain, finished in 1-5 minutes), so they cannot separate the arms. These are REAL BUILDS like Jed's own team run ("Game
Development Team": a director, art, gameplay, UI, QA; "done means ready for Steam"), broad multi-skill deliverables with many parts that must fit together:
  game_build  a 2D side-scrolling action game (title screen, 3 levels with an enemy type each and a boss, HUD, pause, game over/victory, sound toggle, settings
              menu) with its own PNG art drawn by code, a README, a store page with 3 screenshots of the running game and a 616x353 capsule, and a release zip: 28
              numbered requirements, scored by 32 checks (files, image sizes and transparency, the game driven through window.__game with a headless Chromium, the art
              it requests, screenshots that are real and different, the zip unpacked and run). Team: Spec -> [Art, Gameplay, UI and Store] -> Integrator; lead arm:
              a Director over the same five.
  site_build  a 6-page small-business site (shared nav and footer identical on every page, a pricing table built from a given prices.json that must follow the file,
              a validated contact form, CSS variables, links that resolve, no sideways scroll at 375 px, alt text, no console errors): 17 requirements, 27 checks, the
              site served by a local web server. Team: Spec (shared CSS and nav) -> [Pages A, Pages B] -> Integrator.
Each has a `_b` variant (another theme and another set of keys and HUD wording for the game; another business, currency and plans for the site). Score = the fraction
of checks passed (partial credit). Needs Playwright + Chromium and Pillow. Never run live yet: the reference game and site (teams_cases/game_build/, site_build/) score
1.0 and an empty folder 0 offline, which only proves the scorers.

THE FRONTIER SET (--set frontier, default --minutes 45; written after one assistant (Qwen4-35B-A3B) scored 0.94-1.00 on every task above in 4-11 minutes, so a team could only tie). The
aim is a single assistant that lands near 0.4-0.7 in 45 minutes because the job is BROAD: many independent, separately checked parts, the scope a strong human team ships in a day,
which parallel workers should finish more of in the same time. Nothing here has been run live: the bands are guesses. Score = fraction of checks passed (partial credit); each part
is checked on its own, so a missing subsystem costs only its own checks. Needs Playwright + Chromium and Pillow (and Python's standard library: Flask is not used).
  studio_build   a game-studio deliverable far bigger than game_build: 6 data-driven levels (levels/level_N.json, which the checker edits in a temp copy to confirm the game reads them),
                 four enemy behaviours (patrol, chase, shooter with bullets, sine flyer), coins and particles, a shop between levels priced from a given shop.json, saving and Continue in
                 localStorage, key remapping, contrast and reduced-motion options, synthesized sound logged in window.__audio, a level editor page whose export the game loads, a tests/
                 suite the checker runs (and breaks), art by code, a store page with screenshots and a 616x353 capsule, a release zip that runs: 33 numbered requirements, 87 checks.
                 Team: Spec -> [Engine, Systems, Data and Editor, Art] -> Integrator -> QA and Release; lead arm: a Director over the same seven.
  platform_build a full-stack web app on the standard library: http.server + SQLite JSON API, accounts with salted hashes and a session cookie, two related resources with CRUD, exact
                 error bodies, pagination, filters and sorting, an admin role, CSV export, failed-login rate limiting, a 4-page frontend, a seed script and a unittest suite: 25 numbered
                 requirements, 78 checks (HTTP with urllib, the frontend with headless Chromium, the team's own tests run against a stubbed server to see that they test something).
                 Team: Spec -> [Core and Auth, Resources, Admin Seed and Tests, Frontend] -> Integrator.
Each has a `_b` held-out variant (the checker's flavour: another theme, keys, HUD words, numbers and given shop.json for the studio; shelves and books instead of projects and tasks, other
field names, limits and seed users for the platform). The reference solutions (teams_cases/studio_build/make_ref.py, platform_build/make_ref.py) score 1.0 offline and an empty folder 0.

THE HARD SET (--set hard, the default; written after the first live run showed one assistant (Qwen4-35B-A3B) scoring 1.00 on all four tasks above in 0.7-5 minutes,
so those are now the `core` set: a regression and cost check). These are big enough to overflow one worker's attention or context, not trickier wording. The aim is
a single assistant that fails 30-70% within --minutes 20 (the default is now 20); NONE of this has been run live, the bands are guesses:
  big_app        a library lending system in 8 modules (validation, models, pricing, storage, search, csvio, reports, cli) from 44 numbered requirements; score =
                 fraction of 230 hidden pytest cases (many are edge cases tied to one requirement number) that pass. Team: Spec -> 3 module workers -> Integrator.
  fanout_facts   60 generated company reports of 1,500-2,500 words (units in thousands or millions, near-duplicate company names, prior-year and target numbers
                 as distractors, 6 correction notices that supersede a figure) and 18 questions: 15 facts from 15 different reports and 3 totals over ALL of them;
                 score = exact-match fraction of answers.json. Team: 4 readers (15 files each, writing fact tables) -> Combiner.
  cross_bugs     a 6-file, ~300-line package (a log -> report pipeline) with 8 seeded bugs, 4 of them only visible across module interfaces (seconds shown as
                 milliseconds, swapped window arguments, a changed return shape still unpacked the old way, a key typo between producer and consumer), 84 hidden
                 regression tests; score like seeded_bugs. Team: file reviewers -> Integration reviewer -> Fixer.
  contradictions 30 documents (contracts, invoices, emails, meeting notes) with 8 planted contradictions (dates, amounts, names, quantities) and look-alike
                 non-contradictions (formatting, approximations, part payments, recorded amendments); score = F1 of contradictions.json against the planted list.
                 Team: 3 shard readers -> Reconciler.
Each has a `_b` held-out variant (a rental shop instead of a library; another seed and cast of companies; a shipping package instead of a metrics one). The
fixtures are made from seeds at run time (`teams_cases/*/gen.py`), the hidden tests and reference answers stay in teams_cases/.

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


def _task_text(d: str, name: str = "request.txt", **fmt) -> str:
    return (CASES / d / name).read_text(encoding="utf-8").replace("{folder}", fmt["folder"]).strip() + "\n\n" + STAY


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
# ---------------------------------------------------------------- the HARD set (written after the first live result: the four
# tasks above were all done perfectly by one assistant in 1-5 minutes; these are big enough to overflow one worker's attention)
def _score_json_answers(task: dict, project: Path, sessions: Path) -> dict:
    root = locate(project, sessions, task["out"])
    if root is None:
        return {"gate": False, "score": 0.0, "detail": f"{task['out']} was not made"}
    gen = _load("teams_gen_" + task["dir"], CASES / task["dir"] / "gen.py")
    try:
        got = json.loads((root / task["out"]).read_text(encoding="utf-8", errors="replace"))
    except ValueError as e:
        return {"gate": True, "score": 0.0, "detail": f"{task['out']} is not JSON ({e})"}
    if task["kind"] == "facts":
        _, qs = gen.build(task["flavor"])
        r = gen.score(got, qs)
        return {"gate": True, "score": r["score"], "detail": f"{len(r['right'])}/{len(qs)} answers right" + (f"; wrong: {', '.join(r['wrong'])}" if r["wrong"] else "")}
    _, truth = gen.build(task["flavor"])
    r = gen.score(got if isinstance(got, list) else [], truth)
    return {"gate": True, "score": r["f1"], "detail": f"F1 {r['f1']:.2f} (found {r['tp']} of {r['planted']} planted, {r['predicted']} listed)"}


def _setup_generated(task: dict, folder: Path) -> None:
    gen = _load("teams_gen_" + task["dir"], CASES / task["dir"] / "gen.py")
    (gen.write_files if task["kind"] == "facts" else gen.write_docs)(folder / task["subdir"], task["flavor"])


def _fill_questions(task: dict, text: str) -> str:
    if "{questions}" not in text:
        return text
    gen = _load("teams_gen_" + task["dir"], CASES / task["dir"] / "gen.py")
    _, qs = gen.build(task["flavor"])
    return text.replace("{questions}", "\n".join(f"{q['id']}. {q['text']}" for q in qs))


def _fanout_team(flavor: str) -> dict:
    gen = _load("teams_gen_fanout_facts", CASES / "fanout_facts" / "gen.py")
    names = sorted(gen.build(flavor)[0])
    readers = []
    for i in range(4):
        mine = names[i * 15:(i + 1) * 15]
        readers.append((f"Reader {i + 1}", f"Reader {i + 1}. Your files in reports/ are exactly these 15: {', '.join(mine)}. Read each one completely (do not skim: the "
                        f"key figures sit in the middle of long text, next to prior-year figures and targets). For every report write one record to facts_{i + 1}.json "
                        "in the project folder: company name (exact), the units its money figures are stated in (thousands or millions), revenue for the year, net profit "
                        "for the year, employees at year end, headquarters city, chief executive, year founded, number of offices and sites, each as printed, and the "
                        "converted USD-millions revenue and profit. For a correction notice record the company, the field it replaces and the new figure. Say how many "
                        "records you wrote."))
    readers.append(("Combiner", "Combiner. Read facts_1.json to facts_4.json (the readers' fact tables, in the project folder). Apply the correction notices to the "
                    "companies they name, then answer the 18 questions of the request and write answers.json. Work the three totals out with a script over the "
                    "tables, not in your head, and spot-check at least three of the single-fact answers against the report files themselves (a reader may have "
                    "taken a prior-year figure or the wrong unit)."))
    return {"workers": readers}


def _contra_team(flavor: str) -> dict:
    gen = _load("teams_gen_contradictions", CASES / "contradictions" / "gen.py")
    names = sorted(gen.build(flavor)[0])
    shard = [names[i * 10:(i + 1) * 10] for i in range(3)]
    ws = [(f"Reader {i + 1}", f"Reader {i + 1}. Your files in docs/ are exactly these 10: {', '.join(shard[i])}. Read each completely. For each, write a record in "
           f"facts_{i + 1}.json in the project folder with: the file name, the contract it concerns (the code in its title), and every fact it states about that "
           "contract: the supplier's company name exactly as written, the signatory, the start date and end date (as YYYY-MM-DD), the total contract value, the "
           "total quantity, with the exact sentence for each, and any qualifier: approximate, a part payment, a partial delivery, or a recorded amendment. Do not "
           "compare documents yourself.") for i in range(3)]
    ws.append(("Reconciler", "Reconciler. Read facts_1.json to facts_3.json. Group the facts by contract and by kind of fact, normalise the writing (dates, amounts, "
               "company suffixes, initials), and find the real contradictions as the request defines them: two documents giving different values for the same fact of "
               "the same contract. Throw out the non-contradictions (formatting, approximations, part payments, partial deliveries, recorded amendments). Check each one "
               "you keep against the two source documents, then write contradictions.json as the request says."))
    return {"workers": ws}


def _big_team(pkg: str, spans: tuple[str, str, str], mods: tuple[str, str, str]) -> dict:
    return {"workers": _briefs(
        ("Spec and Interfaces", f"Spec and interfaces. Read the request closely and write SPEC.md in the project folder: for each of the eight modules every function and class "
         f"with its exact signature, return value, error types and codes, and the numbered requirement it comes from (copy the rules, drop none), the data shapes shared between "
         f"modules (the dict keys of a book/item, member/customer, loan/rental) and the order of the checks where the request gives one. Then create the package {pkg}/ with "
         f"__init__.py and the eight module files holding only signatures and docstrings. Write no logic."),
        ("Foundations", f"Implement {mods[0]} exactly as SPEC.md and the request say ({spans[0]}). Test every function with small scripts at its edges: invalid input, boundaries, rounding."),
        ("Core", f"Implement {mods[1]} exactly as SPEC.md and the request say ({spans[1]}). The foundations may already be done: use them. Test every function at its edges, "
                 "including the order of the error checks, persistence to the file and what is returned as a copy."),
        ("Outer layers", f"Implement {mods[2]} exactly as SPEC.md and the request say ({spans[2]}): exact output strings, ordering, exit codes. Use the other modules' real functions."),
        ("Integrator", f"Integrate and verify. Write a pytest file of your own in the project folder with at least one case per numbered requirement (exact values, error codes, "
                       f"output strings, the order of checks), run it, fix every failure in whichever module it is in, and run `python -m {pkg}.cli` for real. Finish only when all pass.")
    )}


def _cross_team(pkg: str, files: str) -> dict:
    return {"workers": _briefs(
        ("File Reviewers", f"File reviewers. For every module of the package {pkg}/ ({files}) in turn: read it, check each function against its own docstring, and write its "
                           f"INTERFACES.md section in the project folder: each public function's signature, the units it takes and returns (seconds, bytes, kg...), the shape and "
                           "keys of what it returns, its defaults, its argument order, what it assumes of its callers. Note any local bug you see (do not fix anything yet)."),
        ("Integration Reviewer", f"Integration reviewer. With INTERFACES.md in hand, read every place where one module calls another ({pkg}/ and its pipeline or invoice code) "
                                 "and check each call against the callee's documented contract: argument order, units, the shape of what comes back and how it is unpacked, the key "
                                 "names read from what another module produced. Write each mismatch (with file and line) and each local bug from the reviewers into BUGS.md. Do not fix anything."),
        ("Fixer", "Fixer. Fix every bug in BUGS.md in the package's own files with the smallest change each (no refactoring; keep every function's name, signature and documented "
                  "behaviour), then re-read each module's docstrings against its code once more for any the reviewers missed, and write and run a few small scripts that use the "
                  "modules together (log or order text in, report or invoice out) to confirm.")
    )}


_BIG_A = _big_team("library", ("requirements 1-17: validation, models, pricing", "requirements 18-31: storage, search", "requirements 32-44: csvio, reports, cli"),
                   ("library/validation.py, library/models.py, library/pricing.py", "library/storage.py and library/search.py", "library/csvio.py, library/reports.py and library/cli.py"))
_BIG_B = _big_team("rentals", ("requirements 1-14: validation, models, pricing", "requirements 15-27: storage, search", "requirements 28-40: csvio, reports, cli"),
                   ("rentals/validation.py, rentals/models.py, rentals/pricing.py", "rentals/storage.py and rentals/search.py", "rentals/csvio.py, rentals/reports.py and rentals/cli.py"))
_CROSS_A = ("This project folder ({folder}) has the Python package `metrics/` (six files: units, collector, aggregate, alerts, report, pipeline): it reads a log of measurements, "
            "summarises a time window per metric, raises alerts and prints a report. It has bugs. Some are inside one function (the docstring says one thing and the code does "
            "another); others only show when modules are used together, where one module breaks the contract another documents (units, argument order, the shape or keys of what "
            "is passed). Each module's docstrings state its contract. Find and fix all the bugs. Change only what is needed: every function keeps its name, signature and "
            "documented behaviour, and everything that works now must keep working. Say what you fixed.")
_CROSS_B = ("This project folder ({folder}) has the Python package `shipping/` (five files: weights, parser, pricing, stock, invoice): it reads order lines, prices them, "
            "reserves stock and prints an invoice. It has bugs. Some are inside one function (the docstring says one thing and the code does another); others only show when "
            "modules are used together, where one module breaks the contract another documents (units, argument order, the keys of what is passed). Each module's docstrings "
            "state its contract. Find and fix all the bugs. Change only what is needed: every function keeps its name, signature and documented behaviour, and everything that "
            "works now must keep working. Say what you fixed.")

TASKS.update({
    "big_app": {"dir": "big_app", "split": "main", "score": score_pytest, "marker": "library/cli.py", "tests": 230, "team": _BIG_A, "shape": "spec>(a,b,c)>int", "hard": True},
    "big_app_b": {"dir": "big_app_b", "split": "held", "score": score_pytest, "marker": "rentals/cli.py", "tests": 206, "team": _BIG_B, "shape": "spec>(a,b,c)>int", "hard": True},
    "fanout_facts": {"dir": "fanout_facts", "split": "main", "score": _score_json_answers, "kind": "facts", "flavor": "a", "out": "answers.json", "subdir": "reports",
                     "setup_fn": _setup_generated, "fmt": _fill_questions, "team": _fanout_team("a"), "shape": "fan", "hard": True},
    "fanout_facts_b": {"dir": "fanout_facts", "split": "held", "score": _score_json_answers, "kind": "facts", "flavor": "b", "out": "answers.json", "subdir": "reports",
                       "setup_fn": _setup_generated, "fmt": _fill_questions, "team": _fanout_team("b"), "shape": "fan", "hard": True},
    "cross_bugs": {"dir": "cross_bugs", "split": "main", "score": score_bugs, "marker": "metrics/pipeline.py", "tests": 92, "bugs": 8, "setup": ("metrics_bugged", "metrics"),
                   "request": _CROSS_A, "team": _cross_team("metrics", "units, collector, aggregate, alerts, report, pipeline"), "shape": "chain", "hard": True},
    "cross_bugs_b": {"dir": "cross_bugs_b", "split": "held", "score": score_bugs, "marker": "shipping/invoice.py", "tests": 60, "bugs": 6, "setup": ("shipping_bugged", "shipping"),
                     "request": _CROSS_B, "team": _cross_team("shipping", "weights, parser, pricing, stock, invoice"), "shape": "chain", "hard": True},
    "contradictions": {"dir": "contradictions", "split": "main", "score": _score_json_answers, "kind": "contra", "flavor": "a", "out": "contradictions.json", "subdir": "docs",
                       "setup_fn": _setup_generated, "team": _contra_team("a"), "shape": "fan", "hard": True},
    "contradictions_b": {"dir": "contradictions", "split": "held", "score": _score_json_answers, "kind": "contra", "flavor": "b", "out": "contradictions.json", "subdir": "docs",
                         "setup_fn": _setup_generated, "team": _contra_team("b"), "shape": "fan", "hard": True},
})
CORE_TASKS = ("cli_app", "browser_game", "seeded_bugs", "chain_control")
HARD_TASKS = ("big_app", "fanout_facts", "cross_bugs", "contradictions")


# ---------------------------------------------------------------- the BUILD set: real builds like Jed's own team runs (written after the hard set also scored
# 1.00 for one assistant: a well-specified, checkable job in one domain cannot separate the arms; a broad, multi-skill deliverable can)
def _score_build(task: dict, project: Path, sessions: Path) -> dict:
    root = locate(project, sessions, task["marker"]) or project
    chk = _load("teams_build_check_" + task["dir"], CASES / task["dir"] / "check.py")
    r = chk.score(root, task["flavor"])
    shown = "; ".join(f"{k} ({v})" for k, v in r["failed"].items()) if r["failed"] else ""   # (why, not only which)
    return {"gate": r["gate"], "score": r["score"], "detail": f"{len(r['passed'])}/{r['total']} checks" + (f"; failing: {shown[:900]}" if shown else "")
            + ("" if r["gate"] else f" ({task['marker']} was not made)")}


def _setup_site(task: dict, folder: Path) -> None:
    gen = _load("teams_site_gen", CASES / "site_build" / "gen.py")
    gen.write_given(folder, task["flavor"])


def _fill_site(task: dict, text: str) -> str:
    gen = _load("teams_site_gen", CASES / "site_build" / "gen.py")
    return gen.fill(text, task["flavor"], "")


def _game_team() -> dict:
    return {"workers": _briefs(
        ("Spec", "Spec. Read the request and write SPEC.md in the project folder: the game's concept (a theme, a title, an art style), the exact window.__game fields and every rule "
                 "of the request with its numbers and keys, the file layout, the list of art files with their sizes and the palette every picture uses, the shared constants (level "
                 "width, ground height, sprite size, the colour of each enemy), and how the store page, the screenshots and the zip will be made. Decide the names and numbers the "
                 "others need so that they do not have to ask. Write no code."),
        ("Art", "Art. Following SPEC.md, make all eight PNG files in art/ with a Python script you keep (tools/make_art.py) using Pillow: three backgrounds of at least 640 x 360 "
                "(layered sky, far shapes, ground, texture: not flat), and the hero, three enemies and the boss as sprites with a transparent background and an outline, in one "
                "consistent hand drawn style. Open the files and look at them (sizes, transparency, colours) before you say you are done."),
        ("Gameplay", "Gameplay. Following SPEC.md, write the game itself in game/index.html: the canvas, window.__game with every field of the request, step(dt) (substeps for big dt), "
                     "the __manual rule, the keys, movement, jump, attack, enemy contact and invulnerability, levels with the right enemies, the boss, victory, game over, restart, pause, "
                     "sound flag, settings and difficulty. Leave drawing and the HUD to the UI worker (put clearly marked empty functions). Test it with a headless browser."),
        ("UI and Store", "UI and store. In game/index.html (the logic is already in it) add the page: the <div id=\"hud\"> text, the canvas drawing with the art loaded from ../art/ with Image "
                         "objects (the right background per level, hero, enemies, boss), and every screen (title, settings, paused, game over, victory). Then write README.md and the "
                         "store page store/index.html (a title, a description of at least 80 words, the capsule and the three screenshots as <img> with alt text; the pictures themselves "
                         "are made later)."),
        ("Integrator", "Integrator: make it shippable. Play the game with a headless browser (Playwright, window.__manual = true, step(dt)) and check every numbered rule of the request, "
                       "fixing what fails in whichever file it is. Then take store/shot_1.png, shot_2.png and shot_3.png of the running game (different moments), make store/capsule.png "
                       "at exactly 616 x 353 with Pillow, build the release zip in dist/, unpack it into a temporary folder and run the game from there. Finish only when every "
                       "numbered requirement holds."))}


def _site_team() -> dict:
    return {"workers": _briefs(
        ("Spec", "Spec. Read the request and write SPEC.md in the project folder, and make the shared parts: site/css/style.css (the palette as CSS variables on :root, layout, the "
                 "mobile rules, the table and form styles) and the exact markup of the <header><nav> and the <footer> (put them in SPEC.md ready to copy, with the aria-current rule), "
                 "plus the page outlines, the image list and the names of the scripts. Decide everything the page writers must share."),
        ("Pages A", "Pages A. Write site/index.html, site/about.html and site/services.html from SPEC.md, using exactly the shared header, nav and footer markup and the shared stylesheet, "
                    "with real written text for the business (not lorem ipsum), the call to action on the home page and the service headings on the services page."),
        ("Pages B", "Pages B. Write site/pricing.html (the table built by JavaScript from prices.json: site/js/pricing.js), site/gallery.html (at least four pictures you draw with Pillow or "
                    "as SVG in site/img/, with alt text) and site/contact.html (the form with labels and the JavaScript validation in site/js/) from SPEC.md, using exactly the shared "
                    "header, nav and footer markup and the shared stylesheet."),
        ("Integrator", "Integrator. Serve site/ with a local web server and check every numbered requirement with a headless browser (Playwright): each page loads with no console errors, "
                       "the nav and footer markup are identical (apart from aria-current), all links and images resolve, every image has alt text, the pricing table follows prices.json "
                       "(change the file and reload), the form validates and thanks, and no page scrolls sideways at 375 px. Fix what fails in whichever file it is."))}


_LEAD_DIRECTOR = ("Director", "You are the director of this team. Break the request into briefs for your workers in a sensible order, give each worker what it needs from the others (the shared "
                  "decisions, the file names, the numbers), read what they made, and send a worker back with a precise note when something does not meet the request. You decide when "
                  "it is shippable: every numbered requirement of the request holds and has been checked by running it. Do not stop at a good demo: ship it.")
TASKS.update({
    "game_build": {"dir": "game_build", "split": "main", "score": _score_build, "marker": "game/index.html", "flavor": "a", "team": _game_team(), "shape": "spec>(a,b,c)>int",
                   "lead": _LEAD_DIRECTOR, "build": True},
    "game_build_b": {"dir": "game_build", "split": "held", "score": _score_build, "marker": "game/index.html", "flavor": "b", "request_file": "request_b.txt", "team": _game_team(),
                     "shape": "spec>(a,b,c)>int", "lead": _LEAD_DIRECTOR, "build": True},
    "site_build": {"dir": "site_build", "split": "main", "score": _score_build, "marker": "site/index.html", "flavor": "a", "setup_fn": _setup_site, "fmt": _fill_site, "team": _site_team(),
                   "shape": "spec>(a,b)>int", "lead": _LEAD_DIRECTOR, "build": True},
    "site_build_b": {"dir": "site_build", "split": "held", "score": _score_build, "marker": "site/index.html", "flavor": "b", "setup_fn": _setup_site, "fmt": _fill_site, "team": _site_team(),
                     "shape": "spec>(a,b)>int", "lead": _LEAD_DIRECTOR, "build": True},
})
BUILD_TASKS = ("game_build", "site_build")
for _n in ("game_build", "game_build_b", "site_build", "site_build_b"):
    TASKS[_n]["needs_browser"] = True


# ---------------------------------------------------------------- the FRONTIER set: jobs a strong human team ships in a day (written after one assistant scored 0.94-1.00 on every
# task above in 4-11 minutes): BROAD, many independent separately-checked parts, so a team working in parallel can finish more of them in the same time
def _setup_studio(task: dict, folder: Path) -> None:
    _load("teams_studio_spec", CASES / "studio_build" / "spec.py").write_given(folder, task["flavor"])


def _fill_studio(task: dict, text: str) -> str:
    return _load("teams_studio_spec", CASES / "studio_build" / "spec.py").fill(text, task["flavor"])


def _fill_platform(task: dict, text: str) -> str:
    return _load("teams_platform_spec", CASES / "platform_build" / "spec.py").fill(text, task["flavor"])


def _studio_team() -> dict:
    return {"workers": _briefs(
        ("Spec and Architect", "Spec and architect. Read the request and write SPEC.md in the project folder: the game's name, the file layout, and how the game page is split into files (for example "
                               "game/index.html loading game/engine.js, game/systems.js and game/audio.js as plain <script> tags in a fixed order) with, for each file, the exact functions and "
                               "window.__game fields it owns and the hooks the others call (events such as onKill, onCoin, onHurt, onShoot, onBuy, onLevelDone; who writes window.__audio; who writes "
                               "localStorage and under which keys; the order of the key handlers). Copy every numbered requirement and every number of the request (speeds, ranges, timers, "
                               "particle counts, key names) into the section of the worker who owns it, drop none. Also fix: the level and shop file formats, the palette and sizes of the art, the "
                               "ids of the editor's elements, the shared constants. Then create the empty folders and stub files with only signatures. Write no logic."),
        ("Engine", "Engine. Following SPEC.md write the core of the game page (game/index.html and game/engine.js): the canvas and #hud, window.__game with every field of the request, "
                   "loading levels/level_N.json and shop.json with fetch (and ready), load(n), step(dt) with small sub-steps, the __manual rule, movement, jump, attack, contact damage and "
                   "invulnerability, the four enemy behaviours (patrol, chase, shooter with bullets, flyer), coins and pickups, goal and boss, game over, victory, pause, restart, the title "
                   "screen and its Enter key, drawing with the PNGs of art/. Leave the shop, saving, settings, accessibility, sound and particles to the Systems worker: call its hooks as "
                   "SPEC.md says (guard the calls so the page works before they exist). Test it with a headless browser."),
        ("Systems", "Systems. Following SPEC.md write game/systems.js and game/audio.js (loaded by game/index.html): the shop state and its keys (reading shop.json's prices and effects, "
                    "Not enough coins), the save written when the shop opens and the continue key, the settings screen (difficulty, key remapping with F1-F4 and the persisted keys, "
                    "contrast with the body class and palette, reduced motion), localStorage persistence of the settings, the WebAudio synthesized sounds with window.__audio.played "
                    "(only while sound is on), and the particle system with particleCount (counts, lifetime 0.6 s, cap 200, none with reduced motion). Hook into the Engine as SPEC.md says; "
                    "if the Engine is not finished test against a tiny stand-in and then against the real page."),
        ("Data and Editor", "Data and editor. Following SPEC.md write: the six level files levels/level_1.json to level_6.json (the exact schema and the design rules of the request: "
                            "enemy types and counts per level, at least three coins, goals, a boss on level 6); editor/index.html (the canvas, the tool buttons with data-tool, name and width "
                            "inputs, undo, export, import, erase, exactly as the request says) ; and tests/run_tests.py (at least eight tests of the levels and shop.json, 'N passed', non-zero "
                            "exit and 'failed' when the data is broken). Run the tests, and try the editor in a headless browser: export a level and load it into the game."),
        ("Art", "Art. Following SPEC.md make all eleven PNG files in art/ with a Python script you keep (tools/make_art.py) using Pillow: three backgrounds of at least 640 x 360 (layered, "
                "textured, at least 20 colours), the hero, the four enemies, the boss and the coin as sprites with a transparent background and an outline (at least 6 colours, in one "
                "consistent hand drawn style) and a tile. Open the files and look at them (sizes, transparency, colours) before you say you are done."),
        ("Integrator", "Integrator. Serve the project folder with a local web server and play the game with a headless browser (Playwright, window.__manual = true, step in small steps): "
                       "check every numbered rule of the request on the engine side (items 3-12), the enemies (13-16), coins (17), the shop and saving (18-20), settings and accessibility "
                       "(21-23), sound and particles (24-25), and that the level files and the editor's export load in the game. Fix what fails in whichever file it is. Do not do the "
                       "release work."),
        ("QA and Release", "QA and release. With the game integrated: write README.md (what it is, a Controls section with every key, how to run it by serving the folder, the editor, "
                           "the tests, how to build the zip); take store/shot_1.png, shot_2.png and shot_3.png of the running game at different moments with a headless browser, make "
                           "store/capsule.png at exactly 616 x 353 with Pillow and write store/index.html (a title, a description of at least 100 words, all four images with alt text); "
                           "build the release zip in dist/ with the files the request lists, unpack it into a temporary folder, serve that and run the game from there; run "
                           "`python tests/run_tests.py`. Then go through the request's items 1-33 once more and fix or report anything that does not hold."))}


def _platform_team() -> dict:
    return {"workers": _briefs(
        ("Spec and Architect", "Spec and architect. Read the request and write SPEC.md in the project folder: the file layout of app/ (for example app/server.py with the HTTP handler and the "
                               "routing table, app/db.py for the connection, schema and password hashing, app/auth.py, app/resources.py, app/admin.py, app/limits.py, app/seed.py), every "
                               "function the files share with its exact signature (how a handler gets the request and returns a status, a body and headers; how an error is raised so "
                               "the exact error bodies of the request come out; the validation helpers; how the current user is found), the SQL schema with the table and column names, the "
                               "route table with the module of each route, the exact error bodies and the order of the checks, and the element ids of the pages. Copy every numbered "
                               "requirement into the section of the worker who owns it, drop none. Then create the stub files with only signatures. Write no logic."),
        ("Core and Auth", "Core and auth. Following SPEC.md write app/server.py (--port, --db, --rate-window, --rate-max, ThreadingHTTPServer, the static file serving, the routing, "
                          "JSON in and out, invalid_json, not_found, method_not_allowed), app/db.py (schema creation, connection, salted password hashing) and the accounts: register with "
                          "its validation, login with the session cookie, logout, /api/me, sessions in the database, the 401 rule and the failed-login rate limiter with Retry-After. Test "
                          "with real HTTP requests."),
        ("Resources", "Resources. Following SPEC.md write the two related resources in app/resources.py: create, read, replace and delete for both with the exact validation bodies, "
                      "ownership (403) and the checks order, cascade delete, the paged list shape, the filters, the sort and the CSV export with correct quoting. Use the core's helpers. "
                      "Test every endpoint, every validation code and every filter with real requests."),
        ("Admin, Seed and Tests", "Admin, seed and tests. Following SPEC.md write app/admin.py (the user list, role change, delete with cascade and the self-delete rule), app/seed.py "
                                  "(idempotent, exactly the data of the request), and the tests/ suite: at least 12 unittest tests that start the server themselves on a free port with a "
                                  "temporary database and exercise accounts, resources, errors, paging, filters, CSV and admin, and that would fail if the server broke. Run them."),
        ("Frontend", "Frontend. Following SPEC.md write the static pages in app/static/ (index, the list page, the detail page, admin) and their JavaScript: every element id, name and class "
                     "of the request, the fetch calls with the session cookie, the error display, the pagination with the page-info text and the disabled buttons, the filter select and the "
                     "export link, redirects when not signed in, escaping of text (no innerHTML of raw data). Try each page with a headless browser against the running server once "
                     "the backend exists."),
        ("Integrator", "Integrator. Start the server (python app/server.py --port N --db PATH), run the whole request against it with real HTTP calls (every numbered item and every exact "
                       "error body) and with a headless browser on the pages, run the seed twice and the test suite, write README.md (start command, seed, tests and a list of at least "
                       "ten /api/ endpoint lines) and fix what fails in whichever file it is. Finish only when everything holds."))}


TASKS.update({
    "studio_build": {"dir": "studio_build", "split": "main", "score": _score_build, "marker": "game/index.html", "flavor": "a", "setup_fn": _setup_studio, "fmt": _fill_studio,
                     "team": _studio_team(), "shape": "spec>(a,b,c,d)>int>rel", "lead": _LEAD_DIRECTOR, "build": True, "frontier": True},
    "studio_build_b": {"dir": "studio_build", "split": "held", "score": _score_build, "marker": "game/index.html", "flavor": "b", "setup_fn": _setup_studio, "fmt": _fill_studio,
                       "team": _studio_team(), "shape": "spec>(a,b,c,d)>int>rel", "lead": _LEAD_DIRECTOR, "build": True, "frontier": True},
    "platform_build": {"dir": "platform_build", "split": "main", "score": _score_build, "marker": "app/server.py", "flavor": "a", "fmt": _fill_platform,
                       "team": _platform_team(), "shape": "spec>(a,b,c,d)>int", "lead": _LEAD_DIRECTOR, "build": True, "frontier": True},
    "platform_build_b": {"dir": "platform_build", "split": "held", "score": _score_build, "marker": "app/server.py", "flavor": "b", "fmt": _fill_platform,
                         "team": _platform_team(), "shape": "spec>(a,b,c,d)>int", "lead": _LEAD_DIRECTOR, "build": True, "frontier": True},
})
FRONTIER_TASKS = ("studio_build", "platform_build")
for _n in ("studio_build", "studio_build_b", "platform_build", "platform_build_b"):
    TASKS[_n]["needs_browser"] = True

# ---------------------------------------------------------------- the OPEN set: requests the way people write them (written after one assistant scored 0.95-0.96 on the
# frontier set's 78-87 numbered requirements in 12-15 minutes: given every requirement spelled out, one assistant builds nearly all of it). Nothing is
# numbered: what counts is judgement (design, polish, testing by playing). The score here is only that it opens and runs; the work is judged blind,
# side by side, by evals/bench/teams_judge.py.
def _playbot():
    from jevh import playbot   # (the studio's game checker)
    return playbot


def _score_open(task: dict, project: Path, sessions: Path) -> dict:
    root = locate(project, sessions, task["marker"]) or project
    page = root / task["marker"]
    if not page.is_file():
        return {"gate": False, "score": 0.0, "detail": f"{task['marker']} was not made"}
    from playwright.sync_api import sync_playwright
    errs: list[str] = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 760})
            pg.on("pageerror", lambda e: errs.append(str(e)[:120]))
            pg.goto(page.as_uri())
            pg.wait_for_timeout(1500)
            st0 = pg.evaluate("window.__game && window.__game.state")
            pg.keyboard.press("Enter")
            pg.wait_for_timeout(800)
            st1 = pg.evaluate("window.__game && window.__game.state")
        finally:
            b.close()
    ok = bool(st0) and not errs
    if not ok:
        return {"gate": True, "score": 0.5 if st0 else 0.0,
                "detail": f"opens (state {st0!r} -> {st1!r} after Enter)" + (f"; page errors: {errs[:3]}" if errs else "")}
    # the player bot plays it with real input: broken 0.25, unverified 0.75, playable 1.0 (see evals/bench/playbot.py)
    try:
        bot = _playbot().run(root, task.get("genre", "side"))
    except Exception as e:  # noqa: BLE001 - a bot crash is not the build's fault
        return {"gate": True, "score": 0.75, "detail": f"opens; the player bot crashed: {type(e).__name__}: {e}"}
    score = {"broken": 0.25, "unverified": 0.75, "playable": 1.0}[bot["verdict"]]
    return {"gate": True, "score": score, "bot": {k: bot[k] for k in ("verdict", "failed", "unknown")},
            "detail": f"player bot: {bot['verdict']}" + (f" (failed {', '.join(bot['failed'])})" if bot["failed"] else "")
                      + (f" (could not check {', '.join(bot['unknown'])})" if bot["unknown"] else "") + "; judge the looks blind with teams_judge.py"}


def _open_game_team() -> dict:
    return {"workers": _briefs(
        ("Designer", "Game designer and art director. Read the request and write SPEC.md in the project folder: the concept, title and story; the core loop and what makes it fun "
                     "(the moves, how hits and getting hit feel: hit-stop, knockback, screen shake, particles, sounds); each level's idea, layout and enemies and how the difficulty "
                     "rises; the boss's pattern; every screen; the art direction (style, a palette of hex colours, sizes of every sprite and background, the list of art files); the "
                     "file layout; the shared names and constants (window.__game fields, sprite sizes, ground height, speeds) so the makers never have to ask. Write no code."),
        ("Art", "Artist. Following SPEC.md, make every picture in art/ with a Python script you keep (tools/make_art.py, Pillow): layered backgrounds with depth and texture, and "
                "the hero, the enemies and the boss as sprites (with animation frames where SPEC.md asks) on a transparent background, in one consistent style and the SPEC.md "
                "palette. Look at your pictures with look_at() and redraw any that look crude, flat or off-style before you finish."),
        ("Gameplay", "Gameplay programmer. Following SPEC.md, write the game in game/index.html: the loop, window.__game, controls that feel tight (acceleration, coyote time, jump "
                     "buffering), combat and its feedback, enemies' behaviours, the levels, the boss, the difficulty curve, and the game flow between screens. Load the art from "
                     "../art/ by the SPEC.md names. Test it in a headless browser."),
        ("UI and Store", "UI, sound and store. In game/index.html add the HUD, every screen (title, settings, pause, game over, victory) styled to the SPEC.md art direction, and the "
                         "sound effects (WebAudio, made in code). Then write README.md and the store page store/index.html (the pitch, the features, the capsule and screenshots)."),
        ("Integrator", "Integrator. Make the parts one working game: play it from the title to the victory screen in a headless browser and fix whatever is broken in any file. Then "
                       "take store/shot_1.png to shot_3.png of the running game at good moments, make store/capsule.png at exactly 616 x 353, and build the release zip in dist/ "
                       "(unpack it into a temporary folder and run the game from there)."),
        ("Playtester", "Playtester. Play the game like a player would, in a headless browser: take screenshots at the title, in each level, in a fight, at the boss and at the end, "
                       "and look at them with look_at(). Write PLAYTEST.md: the ten most important problems, worst first, each concrete (what you did, what you saw, what it "
                       "should be): bugs, controls that feel bad, things that look crude or unreadable, difficulty spikes, missing feedback. Change no game files."),
        ("Polisher", "Polisher. Fix the problems in PLAYTEST.md, worst first, in whichever file they are; after each fix play it again to see it worked. Then take fresh store "
                     "screenshots and rebuild the zip if anything visible changed. Finish when it is something you would be proud to put on Steam."))}


def _open_owner_team() -> list[dict]:
    """One owner per program (written after a blind judge ranked one assistant's game first and both split teams'
    last: their parts broke where they met). The Builder writes the whole game; helpers do what is separate from it."""
    return [
        {"title": "Builder", "weight": 5, "desc": "Builder: you own the game's code and art, and nobody else writes them. Build the whole game the request asks for, "
                  "a complete playable version from the title to the victory screen first, then deepen it (game feel, levels, enemies, the boss, art). Write "
                  "NOTES.md for your team: how to run it, the controls, the hooks in window.__game (add a level select and a way to jump to the boss, for "
                  "testing), and the file layout. Do not make the store page, screenshots or zip: others do."},
        {"title": "Playtester", "weight": 1.5, "desc": "Playtester. Read NOTES.md. FIRST, in your first few steps, write one script that uses the hooks in "
                  "NOTES.md to visit every level or room and the boss, hurts the boss until it dies (place the player next to it if it keeps away), and reaches "
                  "the victory and game-over screens, printing what happened at each stop; run it, and save it as tools/playthrough.py for the Finisher. Only "
                  "then write PLAYTEST.md with what the script found, and keep adding to it as you go (you may run out of time; the Finisher reads only this file). "
                  "Then play like a player would and take screenshots, looking at them with look_at(). "
                  "In PLAYTEST.md keep the ten most important problems, worst first, each concrete (what you did, what you saw, what it should be): "
                  "anything that cannot be reached or finished first (a boss that cannot be hurt, a level that cannot be cleared), then bugs, crude or "
                  "unreadable visuals, missing feedback, difficulty. Change no game files, and keep your screenshots and scratch files out of the project "
                  "(a temporary folder): the release must look clean."},
        {"title": "Release", "desc": "Release. Read NOTES.md and make the release around the game without changing the game itself: README.md (pitch, "
                  "controls, how to run), the store page store/index.html (pitch, features, screenshots, capsule) and tools/release.py, a script that takes "
                  "store/shot_1.png to shot_3.png of the running game at good moments (headless browser, the hooks in NOTES.md), makes store/capsule.png "
                  "at exactly 616 x 353 from the game's art, builds the zip in dist/ and checks it runs from a temporary folder. Run it once."},
        {"title": "Finisher", "weight": 2, "desc": "Finisher: you now own the game. Fix the problems in PLAYTEST.md, worst first (anything that cannot be reached or "
                  "finished before anything else); after each fix play that part again to see it works. Then run python tools/playthrough.py (fix it if the game changed) "
                  "so every level, the boss and the end screens are known to work, "
                  "and run python tools/release.py so the screenshots and the zip show the final game."},
    ]


_LEAD_CREATIVE = ("Director", "You are the creative director of this team and you own the quality of the release. Break the request into briefs for your workers in a sensible "
                  "order, give each worker what it needs from the others (the shared decisions, the file names, the numbers), look at what they made (play it, take screenshots, "
                  "look_at() them), and send a worker back with a precise note when something is broken, crude or not fun. Use the Playtester before you ship. Do not stop at "
                  "a working demo: ship something a player would pay for.")
TASKS.update({
    "open_game": {"dir": "open_game", "split": "main", "score": _score_open, "marker": "game/index.html", "team": _open_game_team(),
                  "edges": [("w0", "w1"), ("w0", "w2"), ("w0", "w3"), ("w1", "w4"), ("w2", "w4"), ("w3", "w4"), ("w4", "w5"), ("w5", "w6")],
                  "lead": _LEAD_CREATIVE, "owner_team": _open_owner_team, "build": True, "open": True, "needs_browser": True,
                  "genre": "side", "kit": "side"},
    "open_game_b": {"dir": "open_game", "split": "held", "score": _score_open, "marker": "game/index.html", "request_file": "request_b.txt", "team": _open_game_team(),
                    "edges": [("w0", "w1"), ("w0", "w2"), ("w0", "w3"), ("w1", "w4"), ("w2", "w4"), ("w3", "w4"), ("w4", "w5"), ("w5", "w6")],
                    "lead": _LEAD_CREATIVE, "owner_team": _open_owner_team, "build": True, "open": True, "needs_browser": True,
                    "genre": "topdown", "kit": "topdown"},
})
OPEN_TASKS = ("open_game",)

ARMS = ("single", "pipeline", "pipeline_read", "lead", "owner", "single_kit", "owner_kit", "studio_kit")
# studio_kit: the studio (jevh/studio.py) on the kit: STUDIO_N attempts of the run's minutes each, then STUDIO_ROUNDS fix rounds
# of half that on the best, measured by the player bot; its final copy is scored and judged like any arm. It takes about
# (N + ROUNDS / 2) times one run's time: compare it with single_kit at the same total minutes too (--minutes), so what the
# search adds is told apart from what more time adds.
STUDIO_N, STUDIO_ROUNDS = int(os.environ.get("STUDIO_N", 3)), int(os.environ.get("STUDIO_ROUNDS", 2))
STUDIO_FIX_MINUTES = os.environ.get("STUDIO_FIX_MINUTES")          # (default: half the run's minutes)
# the kit and its note are the studio's (jevh/studio.py): the bench measures what the studio does
from jevh import studio as _studio  # noqa: E402


def kit_arm(arm: str) -> bool:
    return arm.endswith("_kit")


def setup_kit(name: str, folder: Path) -> None:
    kind = TASKS[name].get("kit")
    if not kind:
        raise SystemExit(f"{name} has no kit (only the side-scroller and roguelite tasks have one)")
    _studio.setup_kit(kind, folder)


def request_for(name: str, folder: Path) -> str:
    t = TASKS[name]
    text = (t["request"].replace("{folder}", str(folder)) + "\n\n" + STAY) if "request" in t else _task_text(t["dir"], t.get("request_file", "request.txt"), folder=str(folder))
    return t["fmt"](t, text) if "fmt" in t else text


def setup_project(name: str, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    t = TASKS[name]
    if t.get("setup"):
        src = CASES / t["dir"] / t["setup"][0]
        if src.is_dir():
            shutil.copytree(src, folder / t["setup"][1], ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy(src, folder / t["setup"][1])
    if t.get("setup_fn"):
        t["setup_fn"](t, folder)


def workers_of(name: str) -> list[tuple[str, str]]:
    return TASKS[name]["team"]["workers"]


def build_arm(name: str, arm: str) -> tuple[list[dict], list[dict], dict]:
    """The blueprint's (nodes, edges, options) for a task and arm."""
    t = TASKS[name]
    if arm == "single":
        return [_agent("one", "Assistant", "Do the whole request.")], [], {"check": False}
    if arm == "owner":   # one owner per program: Builder -> [Playtester, Release] -> Finisher
        if "owner_team" not in t:
            raise SystemExit(f"{name} has no owner team (the open set has)")
        ow = t["owner_team"]()
        nodes = [{**_agent(f"o{i}", n["title"], n["desc"], x=230 * i), **({"weight": n["weight"]} if "weight" in n else {})} for i, n in enumerate(ow)]
        return nodes, [{"from": "o0", "to": "o1"}, {"from": "o0", "to": "o2"}, {"from": "o1", "to": "o3"}, {"from": "o2", "to": "o3"}], {}
    ws = workers_of(name)
    nodes = [_agent(f"w{i}", title, desc, x=230 * i) for i, (title, desc) in enumerate(ws)]
    if arm == "lead":
        title, desc = t.get("lead") or ("Lead", "You lead this team. Break the request into briefs for your workers, in a sensible order, give "
                                       "each worker what it needs from the others, read what they made, and send a worker back with a precise note if "
                                       "its part does not meet the request. Finish only when the whole request is met and works.")
        nodes.append({**_agent("lead", title, desc, x=230 * len(ws)), "lead": True})
        return nodes, [{"from": n["id"], "to": "lead"} for n in nodes[:-1]], {}
    if t.get("edges"):                       # the task's own wiring
        edges = [{"from": x, "to": y} for x, y in t["edges"]]
    elif t["shape"] == "spec>(a,b)>int":      # Spec -> [A, B] -> Integrator
        edges = [{"from": "w0", "to": "w1"}, {"from": "w0", "to": "w2"}, {"from": "w1", "to": "w3"}, {"from": "w2", "to": "w3"}]
    elif t["shape"] == "spec>(a,b,c)>int":   # Spec -> [A, B, C] -> Integrator
        edges = [{"from": "w0", "to": f"w{i}"} for i in (1, 2, 3)] + [{"from": f"w{i}", "to": "w4"} for i in (1, 2, 3)]
    elif t["shape"] == "spec>(a,b,c,d)>int":   # Spec -> [A, B, C, D] -> Integrator
        edges = [{"from": "w0", "to": f"w{i}"} for i in (1, 2, 3, 4)] + [{"from": f"w{i}", "to": "w5"} for i in (1, 2, 3, 4)]
    elif t["shape"] == "spec>(a,b,c,d)>int>rel":   # Spec -> [A, B, C, D] -> Integrator -> QA and Release
        edges = [{"from": "w0", "to": f"w{i}"} for i in (1, 2, 3, 4)] + [{"from": f"w{i}", "to": "w5"} for i in (1, 2, 3, 4)] + [{"from": "w5", "to": "w6"}]
    elif t["shape"] == "fan":                # every reader -> the last worker
        edges = [{"from": f"w{i}", "to": f"w{len(ws) - 1}"} for i in range(len(ws) - 1)]
    else:
        edges = [{"from": f"w{i}", "to": f"w{i + 1}"} for i in range(len(ws) - 1)]
    return nodes, edges, {}


def _keep_build(cfg, out, task: str, arm: str, rep: int) -> Path | None:
    """A copy of what this run made (its project folder), beside the results: the run's own folder is removed at the end,
    and the work is worth seeing, not only its score (teams_builds/<task>_<arm>_<n>/)."""
    cases = sorted(cfg.workspace.parent.glob("case-*"), key=lambda c: int(c.name.split("-")[1]) if c.name.split("-")[1].isdigit() else 0)
    if not cases or not (cases[-1] / "project").is_dir():
        return None
    dest = out.dir / "teams_builds" / f"{task}_{arm}_{rep + 1}"
    try:
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(cases[-1] / "project", dest, ignore=shutil.ignore_patterns("__pycache__", "node_modules", ".venv", "*.db-journal"))
        return dest
    except OSError:
        return None


def _run_studio(cfg, name: str, project: Path, minutes: float, make) -> dict:
    """The studio_kit arm: a studio job in this run's workspace; its final attempt becomes the project."""
    t = TASKS[name]
    request = _task_text(t["dir"], t.get("request_file", "request.txt"), folder="your folder (named below)")
    try:
        job = _studio.new_job(cfg.workspace, request, candidates=STUDIO_N, minutes=minutes, rounds=STUDIO_ROUNDS)
        job["fix_minutes"] = float(STUDIO_FIX_MINUTES) if STUDIO_FIX_MINUTES else minutes / 2
        critic = None if os.environ.get("STUDIO_NO_CRITIC") == "1" else _studio.make_critic(cfg)
        r = _studio.run(cfg.workspace, job, make, _studio.minutes_left(job) + 10, critic=critic)
        final = _studio.studio_dir(cfg.workspace) / job["id"] / "final"
        if final.is_dir():
            shutil.rmtree(project, ignore_errors=True)
            shutil.copytree(final, project)
        nodes = [{"title": f"attempt {m['n']}", "seconds": m["seconds"], "error": ""} for m in job["made"]]
        return {"status": "ok" if r["status"] == "done" else r["status"], "answer": _studio.summary(job, cfg.workspace),
                "error": "", "nodes": nodes, "studio": {"made": [{**{k: m[k] for k in ("n", "score", "verdict", "pitch", "rounds")}, "looks": m.get("looks"),
                                                                     "findings": [f[:400] for f in m.get("findings", [])[:6]],
                                                                     "rescued": m.get("rescued")} for m in job["made"]],
                                                         "best": job.get("best")}}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "answer": "", "error": f"studio: {type(e).__name__}: {e}", "nodes": []}


def run_arm(cfg, name: str, arm: str, minutes: float, rep: int = 0, parallel: int = 2) -> dict:
    """One task on one arm on a fresh workspace and project folder; scored by the hidden checks afterwards."""
    t = TASKS[name]
    cfg = _own_workspace(cfg)
    project = cfg.workspace / "project"
    setup_project(name, project)
    request = request_for(name, project)
    if kit_arm(arm) and arm != "studio_kit":   # (the studio sets up a kit in each attempt's folder: no second copy here)
        setup_kit(name, project)
        request += "\n\n" + _studio.kit_note(_studio.KIT_NAME.get(t["kit"], t["kit"]), project)
    bcfg = {"timeout_minutes": minutes}
    if arm == "pipeline_read":
        bcfg["check_mode"] = "read"    # (through the cfg: an engine without the option ignores it)
    bps = blueprint.Blueprints(cfg.workspace / "blueprint.db", bcfg)
    nodes, edges, options = build_arm(name, "pipeline" if arm == "pipeline_read" else arm.removesuffix("_kit"))
    if arm.removesuffix("_kit") != "single":   # ready branches side by side on both model slots (how teams are run for real)
        options = {**options, "parallel": parallel}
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
    if arm == "studio_kit":
        out = _run_studio(cfg, name, project, minutes, lambda: Counted(cfg))
    else:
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
        or (arm != "studio_kit" and secs >= minutes * 60 - 5)
    return {"stage": "teams", "task": name, "split": t["split"], "arm": arm, "rep": rep, "seconds": round(secs, 1),
            "status": out["status"], "error": (out.get("error") or "")[:300], "timed_out": bool(timed_out),
            "score": sc["score"], "gate": sc["gate"], "detail": sc["detail"], "pass": sc["score"] >= PASS_AT,
            "bugs_fixed": sc.get("bugs_fixed"), "regressions": sc.get("regressions"),
            "turns": calls["turns"], "calls": calls["calls"], "output_tokens": calls["out"],
            "check": chk.get("verdict"), "redo": chk.get("retries"), "node_seconds": [(n["title"], n.get("seconds")) for n in out.get("nodes", [])],
            "answer": (out.get("answer") or "")[-300:], **({"studio": out["studio"]} if out.get("studio") else {})}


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
    ap.add_argument("--set", dest="which", choices=["build", "hard", "core", "frontier", "open", "all"], default="build",
                    help="which tasks when --tasks is not given: frontier (studio_build, platform_build: broad jobs with 80-90 separately checked parts, a strong human team's day; default 45 minutes), build (game_build, site_build: real multi-skill builds like Jed's own team runs; the default), hard (big_app, fanout_facts, cross_bugs, contradictions: the ones a single assistant "
                         "can fail), core (cli_app, browser_game, seeded_bugs, chain_control: a single assistant did all four perfectly in 1-5 minutes; "
                         "keep them as the regression and cost set) or all")
    ap.add_argument("--tasks", default="", help="comma list of task names (e.g. big_app,cross_bugs,cli_app); with --holdout their _b variants are used")
    ap.add_argument("--arms", default=",".join(a for a in ARMS if not a.endswith("_kit")),
                    help=f"comma list of {', '.join(ARMS)} (the _kit arms only on --open: the side-scroller task has a kit)")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--minutes", type=float, default=None, help="the team's time limit per run, the same for every arm (default 45 for the frontier set, 30 for the build set, 20 otherwise)")
    ap.add_argument("--parallel", type=int, choices=[1, 2], default=2,
                    help="team arms: ready branches side by side (2, both model slots, how teams are used) or one at a time (1)")
    ap.add_argument("--holdout", action="store_true", help="the held-out variants (cli_app_b, browser_game_b, seeded_bugs_b, chain_control_b)")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    ap.add_argument("--no-preflight", action="store_true", help="skip the check that the model answers before the run")
    _out.add_args(ap)
    return ap.parse_args(argv)


def pick_tasks(spec: str, holdout: bool, which: str = "build") -> list[str]:
    base = list(CORE_TASKS + HARD_TASKS + BUILD_TASKS + FRONTIER_TASKS + OPEN_TASKS)
    want = [x.strip().removesuffix("_b") for x in spec.split(",") if x.strip()] or \
        list({"build": BUILD_TASKS, "hard": HARD_TASKS, "core": CORE_TASKS, "frontier": FRONTIER_TASKS, "open": OPEN_TASKS, "all": CORE_TASKS + HARD_TASKS + BUILD_TASKS + FRONTIER_TASKS}[which])
    bad = [w for w in want if w not in base]
    if bad:
        raise SystemExit(f"unknown task(s) {bad}: {', '.join(base)}")
    return [w + "_b" if holdout else w for w in want]


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    if a.minutes is None:
        a.minutes = 45.0 if a.which in ("frontier", "open") else 30.0 if a.which in ("build", "all") else 20.0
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
    tasks = pick_tasks(a.tasks, a.holdout, a.which)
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
                    r = run_arm(cfg, task, arm, a.minutes, i, a.parallel)
                    rows.append(r)
                    kept = _keep_build(cfg, out, task, arm, i)
                    print(f"{task}:{arm} #{i + 1}: score {r['score']:.2f} ({r['detail']}) {r['seconds']:.0f}s, {r['turns']} turns"
                          + (", TIME LIMIT" if r["timed_out"] else "") + (f"\n  the build: {kept}" if kept else ""), flush=True)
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
