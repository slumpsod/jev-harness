"""The final gate's page check (verify.py _render): served over http on localhost (new) or opened from disk (old).

Opened from disk (file://), a page that is meant to be served looked broken when it wasn't: module scripts blocked
("Access to script at 'file:///...' from origin 'null'"), fetch() of its own files refused, root-absolute paths
("/motion/core/motion.js") pointing at the drive's root. Live (Jev Design films, Qwen4, 2026-12-06): every film was
reported "throws errors ... renders as a blank page" and sent back; one turn then spent 40 minutes trying to make its
film open from disk. The new check serves the page (jevh/page_server.py) and names files that aren't there.

Two parts, each old arm (verify.serve_pages: false = the previous code path) against new (true):

  pages  the check alone, in real headless Chromium, on real pages: the films Qwen4 made in Jev Design and the
         library's example films (needs the jev-design checkout, --design), plus pages written here: ones that work
         only when served (ES modules, fetch, a site whose root is above the page, a library served at "/", a folder
         mounted under a prefix) and must pass, and broken ones that must still fail (script error, blank, a missing
         module / fetch / root-absolute file, a film with a misspelt piece, a film that throws, a film asking for a
         missing picture). No model. --repeat N (default 3) runs each case N times.
  e2e    full harness turns on the live main model, the way the Jev Design app runs one (front_end_designer, strong
         tier, --project jev-design): a 30 s explainer film (the real brief from the 2026-12-06 run), and a small
         café menu page with an ES module and a JSON file (a plain web page the old check also broke). Measures
         bounces from the page check, "Not verified" answers, minutes, steps, and whether the film was rendered.
         --reps N (default 2). ~15 min a film turn on Qwen4.

    python evals/bench/page_check.py                       # pages, both arms, 3 repeats
    python evals/bench/page_check.py --part e2e --reps 2   # full turns (checks the model is idle first)
    python evals/bench/page_check.py --holdout             # the held-out page cases
    python evals/bench/page_check.py --offline             # re-sweep the saved raw results

Needs: Playwright + Chromium; for the films, the jev-design checkout (--design, default ~/Projects/jev-design; its
cases are skipped without it); for e2e, the harness's main model (config models.strong) and Jev as configured.
Written for Qwen4 35B A3B on llama-server (:8086). The e2e part refuses to start while that server's slot is busy
(someone else's task). It writes only to evals/bench/runs/page_check/ and jev-design/workspace/ (git-ignored there): the turns work in
jev-design/workspace/films/_page_check/, beside the app's own films, as the app's turns do.
Results: page_check_raw.json (+ _holdout, _e2e) and page_check_summary.txt, through evals/_out.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALS = HERE.parent
ROOT = EVALS.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(EVALS))

import _out  # noqa: E402

RAW = HERE / "page_check_raw.json"
RAW_HOLDOUT = HERE / "page_check_holdout_raw.json"
RAW_E2E = HERE / "page_check_e2e_raw.json"
SUMMARY = HERE / "page_check_summary.txt"
RUNS = HERE / "runs" / "page_check"
ARMS = {"old": False, "new": True}

# ------------------------------------------------------------------------------------------------ page cases
# (name, expect "pass"|"fail", holdout, kind) ; kind: works-served (old check broke it) | regression | must-fire | film
SELF = {
    "static_ok": ("pass", False, "regression", {"index.html": "<!doctype html><title>Kettle</title><h1>Kettle and Co</h1>"
                  "<p>Warm mugs, slow mornings, open from 8.</p><img src='mug.svg' alt=''>",
                  "mug.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='40' height='40'><circle cx='20' cy='20' r='18'/></svg>"}),
    "canvas_only": ("pass", False, "regression", {"index.html": "<!doctype html><canvas id=c width=300 height=200></canvas>"
                    "<script>const x=c.getContext('2d');x.fillRect(10,10,100,80)</script>"}),
    "script_error": ("fail", False, "must-fire", {"index.html": "<!doctype html><h1>Tracker</h1><p>Your habits, day by day.</p>"
                     "<script>undefinedFn()</script>"}),
    "blank": ("fail", False, "must-fire", {"index.html": "<!doctype html><div id=app></div>"}),
    "module_relative": ("pass", False, "works-served", {
        "index.html": "<!doctype html><main id=app></main><script type=module src='./app.js'></script>",
        "app.js": "import { menu } from './lib.js';\ndocument.getElementById('app').innerHTML = "
                  "'<h1>Menu</h1><ul>' + menu.map(m => '<li>' + m + '</li>').join('') + '</ul>';",
        "lib.js": "export const menu = ['Flat white', 'Filter of the day', 'Cardamom bun'];"}),
    "fetch_json": ("pass", False, "works-served", {
        "index.html": "<!doctype html><h1>Roasts</h1><ul id=l></ul><script>fetch('data.json').then(r => r.json())"
                      ".then(d => l.innerHTML = d.map(x => '<li>' + x.name + ' - ' + x.notes + '</li>').join(''))</script>",
        "data.json": json.dumps([{"name": "House", "notes": "cocoa, hazelnut"}, {"name": "Kenya", "notes": "blackcurrant"}])}),
    "module_missing": ("fail", False, "must-fire", {
        "index.html": "<!doctype html><main id=app><h1>Loading the menu</h1></main><script type=module src='./app.js'></script>",
        "app.js": "import { menu } from './menu-data.js';\ndocument.getElementById('app').textContent = menu.join(', ');"}),
    "fetch_missing": ("fail", False, "must-fire", {
        "index.html": "<!doctype html><h1>Roasts this week</h1><ul id=l></ul><script>fetch('roasts.json').then(r => r.json())"
                      ".then(d => l.innerHTML = d.map(x => '<li>' + x + '</li>').join(''))</script>"}),
    "site_root_above": ("pass", False, "works-served", {
        "blog/post.html": "<!doctype html><link rel=stylesheet href='/css/site.css'><h1>Why we roast slowly</h1>"
                          "<p>Small batches take longer, and taste better for it.</p><script src='/js/menu.js'></script>",
        "css/site.css": "body{font-family:sans-serif}", "js/menu.js": "document.body.dataset.menu = 'ok';"}),
    "abs_missing": ("fail", False, "must-fire", {
        "index.html": "<!doctype html><link rel=stylesheet href='/css/styles.css'><h1>Halden</h1><p>Open every day from 8.</p>"}),
    # held out: written after the code, not looked at while tuning it
    "lib_at_root": ("pass", True, "works-served", {
        "app/page.html": "<!doctype html><div id=r></div><script type=module>import { card } from '/kit/ui.js';"
                         "r.append(card('Single origin', 'Ethiopia, washed'))</script>",
        "vendor/kit/ui.js": "export function card(t, s) { const d = document.createElement('div'); "
                            "d.innerHTML = '<h2>' + t + '</h2><p>' + s + '</p>'; return d; }"}),
    "prefix_mount": ("pass", True, "works-served", {
        "page.html": "<!doctype html><h1>Halden</h1><div id=x></div><script type=module src='/static/app.js'></script>",
        "app.js": "x.textContent = 'Roasted on Mondays, at your door by Wednesday.';"}),
    "module_syntax_error": ("fail", True, "must-fire", {
        "index.html": "<!doctype html><h1>Orders</h1><p>Today's orders</p><script type=module src='./app.js'></script>",
        "app.js": "const orders = [1, 2, 3;\nconsole.log(orders)"}),
    "slow_content": ("pass", True, "borderline", {
        "index.html": "<!doctype html><div id=a></div><script>setTimeout(() => a.innerHTML = '<h1>Welcome back</h1>"
                      "<p>Your next delivery is on Wednesday.</p>', 1500)</script>"}),
    "img_missing_abs": ("fail", True, "must-fire", {
        "index.html": "<!doctype html><h1>Our café</h1><p>Find us on the corner of the market square.</p>"
                      "<img src='/images/cafe-front.jpg' alt='The café'>"}),
}
# films Qwen4 made in Jev Design, and the library's example films: must pass
FILMS = {"halden-1": ("workspace/films/halden-1", False), "halden-sub": ("workspace/films/halden-sub", False),
         "showreel": ("library/motion/films/showreel", False), "halden-sub-2": ("workspace/films/halden-sub-2", True),
         "explainer": ("library/motion/films/explainer", True)}
# broken copies of a real film: must fail.  (base film, find, replace)
BROKEN = {"film_bad_piece": ("workspace/films/halden-1", r'(/motion/pieces/[a-z-]+)(/piece\.js)', r"\1x\2", False),
          "film_throws": ("workspace/films/halden-1", r"film\.ready\(\)", "film.nope();\nfilm.ready()", False),
          "film_missing_picture": ("workspace/films/halden-sub-2", r"(/film/assets/)[\w.-]+\.(jpg|png)", r"\1nope.\2", True)}


def write_pages(root: Path) -> dict[str, tuple[Path, Path]]:
    """case -> (page, project folder)"""
    out = {}
    for name, (_, _, _, files) in SELF.items():
        d = root / name
        shutil.rmtree(d, ignore_errors=True)
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text, encoding="utf-8")
        out[name] = (d / next(iter(files)), d)
    return out


def film_cases(design: Path) -> dict[str, tuple[Path, Path, str, bool]]:
    out = {}
    if not (design / "library/motion/core/motion.js").is_file():
        return out
    for name, (rel, hold) in FILMS.items():
        if (design / rel / "film.html").is_file():
            out[name] = (design / rel / "film.html", design, "pass", hold)
    scratch = design / "workspace/scratch/page_check"
    for name, (rel, pat, rep, hold) in BROKEN.items():
        src = design / rel
        if not (src / "film.html").is_file():
            continue
        d = scratch / name
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(src, d, ignore=shutil.ignore_patterns("out", "logs"))
        text = (d / "film.html").read_text(encoding="utf-8")
        new = re.sub(pat, rep, text, count=1)
        if new == text:
            continue
        (d / "film.html").write_text(new, encoding="utf-8")
        out[name] = (d / "film.html", design, "fail", hold)
    return out


def stored_copy(page: Path, store: Path, name: str) -> Path:
    """What final()/save_artifact do with a page: a copy in the artifact store, with a note of where it was made."""
    store.mkdir(parents=True, exist_ok=True)
    (store / ".origins").mkdir(exist_ok=True)
    dest = store / name
    shutil.copyfile(page, dest)
    (store / ".origins" / name).write_text(str(page.resolve()), encoding="utf-8")
    return dest


# copies in the artifact store (the check used to see only the copy): (case, expect, holdout, kind, source)
COPIES = [("copied_module_page", "pass", False, "works-served", "self:module_relative"),
          ("copied_film", "pass", False, "film", "film:halden-1"),
          ("copied_broken_film", "fail", False, "must-fire", "film:film_throws"),
          ("copied_fetch_page", "pass", True, "works-served", "self:fetch_json"),
          ("copied_film_2", "pass", True, "film", "film:halden-sub-2"),
          ("copied_missing_module", "fail", True, "must-fire", "self:module_missing")]


def run_pages(a) -> dict:
    from jevh.verify import Verifier

    class Cfg:
        raw: dict = {}
    pages = write_pages(RUNS / "pages")
    cases = {n: (p, proj, SELF[n][0], SELF[n][1], SELF[n][2]) for n, (p, proj) in pages.items()}
    for n, (p, proj, exp, hold) in film_cases(Path(a.design).expanduser()).items():
        cases[n] = (p, proj, exp, hold, "film" if exp == "pass" else "must-fire")
    store = RUNS / "store"
    shutil.rmtree(store, ignore_errors=True)
    for name, exp, hold, kind, src in COPIES:
        which, key = src.split(":")
        if key in cases:
            page, proj = cases[key][0], cases[key][1]
            cases[name] = (stored_copy(page, store / name, page.name), proj, exp, hold, kind)
    cases = {n: c for n, c in cases.items() if c[3] == a.holdout}
    rows = []
    for arm, serve in ARMS.items():
        v = Verifier(None, Cfg())
        v.settings = {"serve_pages": serve}
        for name, (page, proj, exp, hold, kind) in cases.items():
            for rep in range(a.repeat):
                t = time.time()
                probs, note = v._render(page, str(proj))
                rows.append({"case": name, "arm": arm, "rep": rep, "expect": exp, "kind": kind, "holdout": hold,
                             "got": "skip" if note.startswith("skipped") else ("fail" if probs else "pass"),
                             "problems": probs, "note": note, "seconds": round(time.time() - t, 2)})
                print(f"{arm:3} {name:22} {rows[-1]['got']:4} (want {exp}) {rows[-1]['seconds']}s  {note[:70]}", flush=True)
    return {"part": "pages", "repeat": a.repeat, "holdout": a.holdout, "rows": rows}


def summarise_pages(raw: dict) -> str:
    rows = raw["rows"]
    lines = [f"Page check ({'held-out' if raw['holdout'] else 'tuning'} cases, {raw['repeat']} repeats): old (file://) vs new (served)", ""]
    by = defaultdict(list)
    for r in rows:
        by[(r["arm"], r["kind"])].append(r["got"] == r["expect"])
    for kind in ("works-served", "film", "regression", "must-fire", "borderline"):
        cells = [f"{arm} {sum(by[(arm, kind)])}/{len(by[(arm, kind)])}" for arm in ARMS if by[(arm, kind)]]
        if cells:
            lines.append(f"  {kind:13} right: " + "   ".join(cells))
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm]
        ok = sum(r["got"] == r["expect"] for r in mine)
        secs = sorted(r["seconds"] for r in mine)
        lines.append(f"  {arm}: {ok}/{len(mine)} right, median {secs[len(secs) // 2]:.1f}s a page" if mine else "")
    lines.append("")
    wrong = defaultdict(list)
    for r in rows:
        if r["got"] != r["expect"]:
            wrong[(r["arm"], r["case"])].append(r)
    for (arm, case), rs in sorted(wrong.items()):
        lines.append(f"  WRONG {arm} {case}: got {rs[0]['got']} x{len(rs)} (want {rs[0]['expect']}): "
                     + (" | ".join(rs[0]["problems"]) or rs[0]["note"])[:300])
    flaky = [c for c in {r["case"] for r in rows} for arm in ARMS
             if len({r["got"] for r in rows if r["case"] == c and r["arm"] == arm}) > 1]
    if flaky:
        lines.append(f"  varied between repeats: {', '.join(sorted(set(flaky)))}")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ e2e turns
BRIEF_FILM = """A 30-second explainer film for Halden Coffee's new subscription, 16:9, 1920x1080. Halden is a small coffee roaster in
Antwerp. What to say:
- How it works, three steps: pick your beans; we roast them on Monday; they reach you by Wednesday.
- What subscribers order (share of orders): house blend 46%, single origin 32%, decaf 22%.
- A subscriber's words: "The freshest coffee I've had at home." (Marta V., subscriber since 2024)
- It's on their website: a full-page screenshot of the site is in your folder at assets/halden-site.jpg (show it).
- End: "Subscribe at halden.coffee".
Mood: warm and calm. No other photos were given: catalogue placeholders are fine if you use any."""

JOB_FILM = """Make a film: a motion-graphics video, rendered to MP4.

The brief:
{brief}

Your folder is {d} : write film.html there (and anything else the film needs). Your working directory is somewhere
else, so use full paths.

Read first: {root}\\docs\\making-a-film.md (how a film works, the one rule, the craft rules, and the order to work
in) and {root}\\library\\motion\\PIECES.md (the pieces you build from, with their knobs). The two examples (showreel and explainer, between them every piece) are in {root}\\library\\motion\\films\\ . Don't read the core's or the pieces' code unless a card
leaves you stuck. Pick a scheme from {root}\\library\\schemes.json that fits the mood. (The harness's "Skills you can
use" were learned on other jobs and give other paths: this job's instructions win, so don't open them.)

Check with: python {root}\\tools\\render_motion.py {d} --check   (look at out\\sheet.png, fix what it reports)
Render with: python {root}\\tools\\render_motion.py {d} --out {d}\\out\\film.mp4

Write the whole film early (within your first few steps), then check, look, fix and render: the turn is cut off
after an hour. Decide and write rather than deliberating at length. When it is rendered, hand over both
{d}\\film.html and {d}\\out\\film.mp4, and reply with its length, its scenes, and anything you guessed."""

JOB_MENU = """Build a small web page for Halden Coffee's café menu in the folder {d} (full paths: your working directory is
somewhere else). Keep the menu's data in menu.json (at least six drinks and three pastries, with prices in euros), and
the page's code in an ES module, app.js, loaded from index.html with <script type="module">, that reads menu.json with
fetch() and draws the menu in two sections. Warm, calm styling in a style.css. Hand over index.html when it works."""

E2E = {"film": (JOB_FILM, 3600), "menu": (JOB_MENU, 1200)}


def strong_url() -> str:
    from jevh.config import load_config
    m = (load_config().models or {}).get("strong") or {}
    url = (m.get("base_url") or m.get("url") or "") if isinstance(m, dict) else ""
    return url.rstrip("/").removesuffix("/v1") or "http://127.0.0.1:8086"


def slot_busy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/slots", timeout=10) as r:
            return any(s.get("is_processing") for s in json.loads(r.read()))
    except Exception:  # noqa: BLE001 - no /slots (not llama-server): can't tell
        return False


def work_dir(folder: Path, design: Path) -> Path:
    """Where the turn works: inside jev-design's workspace, where the app puts a project's films (the first run put it
    in this bench's own folder, where no page check could find the film library: all its runs were void)."""
    return design / "workspace" / "films" / "_page_check" / folder.name


def child(arm: str, case: str, folder: Path, design: Path) -> None:
    """One turn in this process (the parent kills it at the time limit); events to folder/events.json."""
    from jevh.config import load_config
    from jevh.orchestrator import Harness
    cfg = load_config()
    cfg.workspace = folder / "ws"
    cfg.raw = {**cfg.raw, "learning": False, "verify": {**(cfg.raw.get("verify") or {}), "serve_pages": ARMS[arm]},
               "failures": {**(cfg.raw.get("failures") or {}), "audit": 0}}
    events: list = []
    t0 = time.time()

    def on_event(k, d):
        events.append([round(time.time() - t0, 1), k, d])
        if k in ("verify", "final", "done"):
            (folder / "events.json").write_text(json.dumps(events, default=str), encoding="utf-8")
    h = Harness(cfg, on_event=on_event)
    h.learning, h.tier_mode = False, "strong"
    h._ask_user = lambda *a, **k: "No one is at the terminal: decide, and say what you assumed."
    h.set_project(str(design))
    d = work_dir(folder, design)
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    if case == "film":
        shot = design / "workspace/films/halden-sub/assets/halden-site.jpg"
        if shot.is_file():
            (d / "assets").mkdir(exist_ok=True)
            shutil.copy(shot, d / "assets/halden-site.jpg")
    job = E2E[case][0].format(brief=BRIEF_FILM, d=d, root=design)
    try:
        r = h.turn(job, force="front_end_designer")
        answer, err = r.answer, None
    except Exception as e:  # noqa: BLE001
        answer, err = "", f"{type(e).__name__}: {e}"
    (folder / "events.json").write_text(json.dumps(events, default=str), encoding="utf-8")
    (folder / "result.json").write_text(json.dumps({"answer": answer, "error": err}), encoding="utf-8")


def run_e2e(a) -> dict:
    url = strong_url()
    design = Path(a.design).expanduser()
    rows = []
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("AI_AGENT", "CLAUDE"))}
    env |= {"PYTHONIOENCODING": "utf-8", "JEVH_NO_LEARN": "1"}
    for rep in range(a.reps):
        for case in a.cases.split(","):
            for arm in a.arms.split(","):
                if slot_busy(url):
                    print(f"{url} is busy (someone else's task): waiting", flush=True)
                    while slot_busy(url):
                        time.sleep(60)
                folder = RUNS / "e2e" / f"{case}__{arm}__r{rep}"
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir(parents=True)
                t = time.time()
                with open(folder / "child.log", "w", encoding="utf-8") as log:
                    p = subprocess.Popen([sys.executable, __file__, "--child", arm, case, str(folder), "--design", str(design)],
                                         stdout=log, stderr=subprocess.STDOUT, env=env, cwd=str(ROOT))
                    try:
                        p.wait(timeout=E2E[case][1])
                        cut = False
                    except subprocess.TimeoutExpired:
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)] if os.name == "nt" else ["kill", "-9", str(p.pid)],
                                       capture_output=True)
                        cut = True
                rows.append(e2e_row(case, arm, rep, folder, time.time() - t, cut, work_dir(folder, design)))
                print(json.dumps({k: rows[-1][k] for k in ("case", "arm", "rep", "minutes", "steps", "render_bounces",
                                                            "not_verified", "delivered", "cut_off")}), flush=True)
    return {"part": "e2e", "rows": rows}


def e2e_row(case, arm, rep, folder: Path, secs: float, cut: bool, work: Path) -> dict:
    ev = json.loads((folder / "events.json").read_text(encoding="utf-8")) if (folder / "events.json").is_file() else []
    res = json.loads((folder / "result.json").read_text(encoding="utf-8")) if (folder / "result.json").is_file() else {}
    verdicts = [d for _, k, d in ev if k == "verify"]
    render = [p for v in verdicts for p in v.get("problems", []) if re.search(r"throws errors|blank page|asks for files", p)]
    notes = [f"{k}: {n}" for v in verdicts for k, n in (v.get("checks") or {}).items() if k.startswith("render")]
    delivered = (work / "out/film.mp4").is_file() if case == "film" else (work / "index.html").is_file()
    answer = res.get("answer", "")
    return {"case": case, "arm": arm, "rep": rep, "minutes": round(secs / 60, 1), "cut_off": cut, "error": res.get("error"),
            "steps": sum(1 for _, k, _ in ev if k == "code"), "verifies": len(verdicts),
            "bounces": sum(1 for v in verdicts if v.get("bounced")), "render_bounces": sum(
                1 for v in verdicts if v.get("bounced") and any(re.search(r"throws errors|blank page|asks for files", p)
                                                               for p in v.get("problems", []))),
            "render_problems": render[:6], "render_notes": notes[-4:], "not_verified": "Not verified" in answer,
            "delivered": delivered, "answer": answer[-1500:]}


def summarise_e2e(raw: dict) -> str:
    rows = raw["rows"]
    lines = ["Page check, full turns on the live main model: old (file://) vs new (served)", ""]
    for case in sorted({r["case"] for r in rows}):
        for arm in ARMS:
            rs = [r for r in rows if r["case"] == case and r["arm"] == arm]
            if not rs:
                continue
            mins = sorted(r["minutes"] for r in rs)
            lines.append(f"  {case:5} {arm}: delivered {sum(r['delivered'] for r in rs)}/{len(rs)}, sent back by the page "
                         f"check in {sum(r['render_bounces'] > 0 for r in rs)}/{len(rs)}, 'Not verified' "
                         f"{sum(r['not_verified'] for r in rs)}/{len(rs)}, cut off {sum(r['cut_off'] for r in rs)}, "
                         f"median {mins[len(mins) // 2]} min, steps {[r['steps'] for r in rs]}")
    lines.append("")
    for r in rows:
        if r["render_problems"] or r["error"] or r["cut_off"]:
            lines.append(f"  {r['case']} {r['arm']} r{r['rep']}: " + (r["error"] or "") + (" CUT OFF " if r["cut_off"] else "")
                         + " | ".join(r["render_problems"][:2])[:300])
    for r in rows:
        if r["render_notes"]:
            lines.append(f"  {r['case']} {r['arm']} r{r['rep']} render notes: {' ; '.join(r['render_notes'])[:300]}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--part", choices=["pages", "e2e"], default="pages")
    ap.add_argument("--repeat", type=int, default=3, help="pages: runs of each case per arm")
    ap.add_argument("--reps", type=int, default=2, help="e2e: turns of each case per arm")
    ap.add_argument("--cases", default="film,menu", help="e2e cases")
    ap.add_argument("--arms", default="old,new")
    ap.add_argument("--design", default=str(Path.home() / "Projects/jev-design"))
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--child", nargs=3, metavar=("ARM", "CASE", "DIR"), help=argparse.SUPPRESS)
    _out.add_args(ap)
    a = ap.parse_args()
    if a.child:
        return child(a.child[0], a.child[1], Path(a.child[2]), Path(a.design).expanduser())
    dest = _out.Out.of(a)
    path = RAW_E2E if a.part == "e2e" else (RAW_HOLDOUT if a.holdout else RAW)
    if a.offline:
        raw = json.loads(dest.read(path).read_text(encoding="utf-8"))
    else:
        raw = run_e2e(a) if a.part == "e2e" else run_pages(a)
        dest.write(path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
    text = summarise_e2e(raw) if raw["part"] == "e2e" else summarise_pages(raw)
    print("\n" + text)
    if not a.offline:
        name = {"e2e": "page_check_e2e_summary.txt"}.get(a.part, "page_check_holdout_summary.txt" if a.holdout else SUMMARY.name)
        dest.write(HERE / name).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
