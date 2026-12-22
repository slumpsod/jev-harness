"""Does the live team board make parts fit that are made at the same time? The same teams with the board on and off.

    python evals/bench/team_board.py --url http://127.0.0.1:8093/v1 --repeat 4   # the main cases, board on and off
    python evals/bench/team_board.py --holdout                                   # the held-out cases (not tuned to)
    python evals/bench/team_board.py --offline                                   # re-sweep the committed raw results

Needs: a running llama.cpp, Strata or other OpenAI-compatible server. Designed for Qwen4-35B-A3B on Strata with 4 slots.
It uses the server as it is: it never starts, stops or swaps one, and does not begin while it is busy. No Jev is needed
(jev.mode none). Everything is written to a throwaway workspace.

Every case is a team at work at the same time (blueprint.run_blueprint, real Harnesses), scored by code: what they made is
run, or read.
  fit       - one part must use what another settles (a file's format, a function's name), and the request does not say it
  same file - two of them must both get their work into one file
  apart     - their parts have nothing to do with each other: the board must not fire or cost anything here (regression)

Reported per arm: teams right, notes and same-file warnings, model steps, tokens, time. The board is wrong if: `on` is not
right more often than `off` on fit and same file; `apart` gets worse, or fills with notes; or it costs much more time.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]   # (this folder's calendar.py is not the stdlib's)
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent))
import importlib.util  # noqa: E402

import _out  # noqa: E402
from jevh import blueprint, context  # noqa: E402
from jevh.config import load_config  # noqa: E402
from jevh.orchestrator import Harness  # noqa: E402

_spec = importlib.util.spec_from_file_location("blueprint_parallel", HERE / "blueprint_parallel.py")
bpar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bpar)

RAW, SUMMARY = HERE / "team_board_raw.json", HERE / "team_board_summary.txt"


def _runs(folder: Path, script: str, *want: str) -> list[str]:
    """Run what they made, in their folder: -> what is wrong (every number wanted must be in what it prints)."""
    if not (folder / script).is_file():
        return [f"{script} is missing"]
    try:
        r = subprocess.run([sys.executable, script], cwd=folder, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return [f"{script} did not finish"]
    if r.returncode:
        return [f"{script}: {(r.stderr.strip().splitlines() or ['failed'])[-1].replace(str(folder), 'team')[:140]}"]
    got = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", r.stdout.replace(",", ""))]
    return [f"{script}: no {w} in {r.stdout.strip()[:80]!r}" for w in want if not any(abs(g - float(w)) < 0.006 for g in got)]


def _has(folder: Path, name: str, *want: str) -> list[str]:
    try:
        text = (folder / name).read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return [f"{name} is missing"]
    return [f"{name}: no {w!r}" for w in want if w.lower() not in text]


def _settings(folder: Path, want: dict) -> list[str]:
    try:
        d = json.loads((folder / "settings.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        return [f"settings.json: {type(e).__name__}"]
    return [f"settings.json: {k} is {d.get(k)!r}" for k, v in want.items() if d.get(k) != v]


def _a(title: str, desc: str) -> dict:
    return bpar._agent(title.lower(), title, desc)


CASES = [
    {"name": "price_file", "kind": "fit", "split": "main",
     "request": "A small shop kit. The products: tea 4.50, coffee 7.25, mug 12.00, kettle 38.90, honey 6.10.",
     "nodes": [_a("Catalog", "Save the products and their prices as one data file in the team folder. You choose the file's name and format."),
               _a("Total", "Write total.py in the team folder. Run there with no arguments, it reads the products from Catalog's data file and "
                           "prints the sum of all prices. Read the file: do not copy the prices into your code."),
               _a("Sale", "Write sale.py in the team folder. Run there with no arguments, it reads the products from Catalog's data file and "
                          "prints each product with its price at half price. Read the file: do not copy the prices into your code.")],
     "score": lambda d: _runs(d, "total.py", "68.75") + _runs(d, "sale.py", "2.25", "19.45")},
    {"name": "shapes_module", "kind": "fit", "split": "main", "request": "A little geometry program in Python.",
     "nodes": [_a("Shapes", "Write one Python module in the team folder with functions for the area of a circle, a rectangle and a triangle "
                            "(from its three sides). You choose the names of the module and the functions."),
               _a("App", "Write app.py in the team folder. Run there with no arguments, it prints the areas of a circle of radius 3, a 4 by 5.5 "
                         "rectangle and a triangle with sides 3, 4 and 5, each with two decimals. It must import Shapes' module for the maths.")],
     "score": lambda d: _runs(d, "app.py", "28.27", "22", "6")},
    {"name": "one_page", "kind": "same file", "split": "main", "request": "A one-page website for the Harbour Cafe, all in index.html.",
     "nodes": [_a("Top", "The top part of index.html in the team folder: the heading 'Harbour Cafe' and the line 'Open 7 to 4, closed Mondays'."),
               _a("Menu", "The menu part of index.html in the team folder: a list with 'Flat white', 'Rye toast' and 'Lemon cake'."),
               _a("Contact", "The contact part of index.html in the team folder: '12 Quay Street' and 'hello@harbour.example'.")],
     "score": lambda d: _has(d, "index.html", "Harbour Cafe", "closed Mondays", "Flat white", "Lemon cake", "12 Quay Street", "hello@harbour.example")},
    {"name": "four_tables", "kind": "apart", "split": "main", "request": "Make the multiplication table files, one file per assistant.",
     "nodes": [bpar._table(k) for k in (3, 7, 8, 13)],
     "score": lambda d: [f"table_{k}.txt" for k in (3, 7, 8, 13) if not (d / f"table_{k}.txt").is_file() or
                         [int(x) for x in re.findall(r"\d+", (d / f"table_{k}.txt").read_text(errors="replace"))] != [k * i for i in range(1, 13)]]},
    {"name": "readings", "kind": "fit", "split": "held",
     "request": "A temperature log. The readings, in order: 18.5, 31.2, 29.9, 35.0, 22.4, 30.6 degrees Celsius, one an hour from 08:00.",
     "nodes": [_a("Log", "Save the readings with their times as one data file in the team folder. You choose its name and format."),
               _a("Alarm", "Write alarm.py in the team folder. Run there with no arguments, it reads Log's data file and prints how many readings are "
                           "over 30 degrees, and nothing else. Read the file: do not copy the readings into your code."),
               _a("Average", "Write average.py in the team folder. Run there with no arguments, it reads Log's data file and prints the average "
                             "temperature with two decimals. Read the file: do not copy the readings into your code.")],
     "score": lambda d: _runs(d, "alarm.py", "3") + _runs(d, "average.py", "27.93")},
    {"name": "one_settings_file", "kind": "same file", "split": "held", "request": "The settings of a small game, all in one flat JSON file, settings.json.",
     "nodes": [_a("Sound", "Put the sound settings into settings.json in the team folder: music_volume 40, effects_volume 75."),
               _a("Screen", "Put the screen settings into settings.json in the team folder: width 1280, height 720.")],
     "score": lambda d: _settings(d, {"music_volume": 40, "effects_volume": 75, "width": 1280, "height": 720})},
    {"name": "two_poems", "kind": "apart", "split": "held", "request": "Two short texts for a wall calendar.",
     "nodes": [_a("Winter", "Write winter.txt in the team folder: four lines about snow, with the word 'snow' in them."),
               _a("Summer", "Write summer.txt in the team folder: four lines about the sea, with the word 'sea' in them.")],
     "score": lambda d: _has(d, "winter.txt", "snow") + _has(d, "summer.txt", "sea")},
]


def run_case(cfg, model: str, case: dict, board: bool, timeout: float) -> dict:
    bps = blueprint.Blueprints(cfg.workspace / "blueprint.db")
    bp = bps.save(f"{case['name']} {board}", case["nodes"], [], options={"parallel": len(case["nodes"]), "check": False, "board": board})
    n, lock = {"steps": 0, "tokens_in": 0, "tokens_out": 0}, threading.Lock()

    def make(on_event):
        def hear(kind, data):
            if kind == "done":
                r = data["result"]
                with lock:
                    n["steps"], n["tokens_in"], n["tokens_out"] = (n["steps"] + r.steps, n["tokens_in"] + r.input_tokens,
                                                                   n["tokens_out"] + r.output_tokens)
            on_event(kind, data)
        return Harness(cfg, on_event=hear, model_override=f"bench:{model}")
    t0 = time.time()
    try:
        out = blueprint.run_blueprint(bp, case["request"], bps.get, make, threading.Event(), timeout,
                                      cfg={**bps.cfg, "timeout_minutes": timeout / 60})
    finally:
        bps.close()
    seconds = round(time.time() - t0, 1)
    folder = cfg.workspace / "sessions" / out["session"] / "team"
    problems = case["score"](folder) + ([out["error"]] if out["status"] != "ok" else [])
    notes = out.get("board") or []
    return {"case": case["name"], "kind": case["kind"], "split": case["split"], "arm": "on" if board else "off", "pass": not problems,
            "problems": problems, "seconds": seconds, **n, "notes": sum(x["kind"] == "note" for x in notes),
            "warnings": sum(x["kind"] == "clash" for x in notes), "board": [f"#{x['n']} {x['title']}: {x['text']}" for x in notes],
            "files": sorted(p.name for p in folder.rglob("*") if p.is_file())[:30] if folder.is_dir() else []}


def summarize(saved: dict) -> str:
    out = [f"{saved['model']}, {saved['slots']} slots, {saved['repeat']} repeats{', held-out cases' if saved['holdout'] else ''}"]
    rows, med = saved["rows"], statistics.median
    for kind in ("fit", "same file", "apart"):
        for arm in ("off", "on"):
            rs = [r for r in rows if r["kind"] == kind and r["arm"] == arm]
            if rs:
                out.append(f"  {kind:9} board {arm:3}: {sum(r['pass'] for r in rs)}/{len(rs)} right, {sum(r['notes'] for r in rs)} notes, "
                           f"{sum(r['warnings'] for r in rs)} same-file warnings; per team {med([r['steps'] for r in rs]):.0f} steps, "
                           f"{med([r['tokens_in'] for r in rs]) / 1000:.0f}k tokens read, {med([r['tokens_out'] for r in rs]) / 1000:.1f}k written, "
                           f"{med([r['seconds'] for r in rs]):.0f} s")
    bad = [r for r in rows if not r["pass"]]
    return "\n".join(out + (["failing:"] + [f"  {r['case']} {r['arm']}: {'; '.join(r['problems'])[:200]}" for r in bad] if bad else ["nothing failing"]))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", help="the model server (default: the config's strong model's)")
    ap.add_argument("--model", help="the model's name (default: what the server says it is)")
    ap.add_argument("--repeat", type=int, default=4)
    ap.add_argument("--arms", default="off,on")
    ap.add_argument("--case", help="only this case")
    ap.add_argument("--holdout", action="store_true", help="the held-out cases instead of the main ones")
    ap.add_argument("--timeout", type=float, default=600, help="seconds a team may take")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    out = _out.Out.of(a)
    raw, summary = (p.with_name(p.name.replace("board_", "board_holdout_")) if a.holdout else p for p in (RAW, SUMMARY))
    if a.offline:
        print(summarize(json.loads(out.read(raw).read_text(encoding="utf-8"))))
        return 0
    cfg = load_config()
    url = a.url or ((cfg.providers or {}).get(((cfg.models or {}).get("strong") or {}).get("provider") or "") or {}).get("base_url")
    if not url:
        print("say which model server: --url http://127.0.0.1:PORT/v1")
        return 2
    props = context.server_props(url, fresh=True) or {}
    root, model = context.server_root(url), a.model or props.get("model")
    if not model:
        print(f"{url} does not say its model (is it up?): pass --model")
        return 2
    if not bpar.wait_idle(root, 5):
        print(f"{url} is busy with something else: not starting")
        return 2
    print(f"{model} at {url}", flush=True)
    bpar.set_up(cfg, url)
    rows: list[dict] = []
    saved = {"model": model, "slots": props.get("slots") or 0, "repeat": a.repeat, "holdout": a.holdout, "rows": rows}
    try:
        for i in range(a.repeat):
            for case in [c for c in CASES if (c["split"] == "held") == a.holdout and a.case in (None, c["name"])]:
                arms = a.arms.split(",")
                for arm in arms if i % 2 == 0 else arms[::-1]:   # (interleaved, each first in turn: drift hits both alike)
                    bpar.wait_idle(root)
                    r = run_case(cfg, model, case, arm == "on", a.timeout)
                    rows.append(r)
                    print(f"{case['name']} board {arm} #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])[:160]} "
                          f"({r['seconds']} s, {r['steps']} steps, {r['notes']} notes, {r['warnings']} warnings)", flush=True)
                    out.write(raw).write_text(json.dumps(saved, indent=1), encoding="utf-8")   # (kept as it goes)
    finally:
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    text = summarize(saved)
    print("\n" + text)
    out.write(summary).write_text(text + "\n", encoding="utf-8")
    print(f"\nraw results: {out.where(out.write(raw))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
