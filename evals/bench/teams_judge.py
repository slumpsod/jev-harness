"""Blind side-by-side judging of builds from the open set (evals/bench/teams.py --set open keeps each run's build in
teams_builds/<task>_<arm>_<n>/). A checklist cannot score "make a polished game good enough for Steam": what counts is
judgement, so the builds are compared two at a time by a judge that sees the same evidence for both (screenshots of the
title, of play driven by a fixed key script, of the store page and capsule; the README; the file list; page errors) and
does not know which is which. Every pair is judged in both orders (a judge leans to the first or the second), and a
pair counts as a win only when both orders agree; otherwise it is a tie.

    python evals/bench/teams_judge.py --builds DIR [--ref NAME=PATH ...] [--judge strong] [--repeat 1]
    python evals/bench/teams_judge.py --offline            # re-print the saved verdicts

The judge is the harness's model by default (models.strong); --judge names another models: entry. A local judge
judging its own model's work is a weaker witness than a stronger outside judge, so the summary says which judge it was.
Needs Playwright + Chromium and a model that takes images.
"""
from __future__ import annotations

import argparse
import base64
import itertools
import json
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]   # (calendar.py in this folder shadows the stdlib's)
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE.parent))

import _out  # noqa: E402

RAW = HERE / "teams_judge_raw.json"
PLAY_KEYS = ["Space", "ArrowUp", "x", "z", "j", "k"]   # (jump and attack keys most games use: one is pressed every 0.4 s)

RUBRIC = """You are judging two browser games made from the same request, as a demanding Steam curator would. The request was:

{request}

You get, for Game A and then Game B: screenshots (the title screen; three moments of play while a script holds Right and
presses jump/attack keys; the pause screen; the store page; the capsule image), the README's start, the file list, and any
page errors. The script does not know the controls, so a game that moves or reacts to it at all is fine; judge what
you see, not how well the script played.

Score each game from 1 to 10 on: visuals (art quality, style, consistency, readability), game_feel (what play shows:
motion, feedback, enemies, effects, HUD), completeness (screens, levels, store page, capsule, README, release), and
polish (does it look like a finished product or a prototype). Then say which game is better overall as a product.

Answer with JSON only:
{{"A": {{"visuals": n, "game_feel": n, "completeness": n, "polish": n}}, "B": {{...}}, "better": "A" | "B" | "tie", "why": "two sentences"}}"""


def capture(root: Path, shots: Path) -> dict:
    """The evidence for one build: screenshot paths and facts."""
    from playwright.sync_api import sync_playwright
    shots.mkdir(parents=True, exist_ok=True)
    ev: dict = {"name": root.name, "images": [], "errors": [], "files": [], "readme": ""}
    files = [p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    ev["files"] = [f"{p.relative_to(root).as_posix()} ({p.stat().st_size // 1024} KB)" for p in sorted(files)][:60]
    rd = root / "README.md"
    ev["readme"] = rd.read_text(encoding="utf-8", errors="replace")[:1200] if rd.is_file() else "(no README.md)"
    page = root / "game" / "index.html"
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 760})
            pg.on("pageerror", lambda e: ev["errors"].append(str(e)[:160]))
            if page.is_file():
                pg.goto(page.as_uri())
                pg.wait_for_timeout(1500)
                _shot(pg, shots / "1_title.png", ev, "title screen")
                pg.keyboard.press("Enter")
                pg.wait_for_timeout(600)
                pg.keyboard.down("ArrowRight")
                t0, k = time.time(), 0
                for label, at in (("play, 2 s in", 2.0), ("play, 5 s in", 5.0), ("play, 9 s in", 9.0)):
                    while time.time() - t0 < at:
                        pg.keyboard.press(PLAY_KEYS[k % len(PLAY_KEYS)])
                        k += 1
                        pg.wait_for_timeout(400)
                    _shot(pg, shots / f"2_{int(at)}s.png", ev, label)
                pg.keyboard.up("ArrowRight")
                pg.keyboard.press("Escape")
                pg.wait_for_timeout(400)
                _shot(pg, shots / "3_pause.png", ev, "after Escape (pause)")
            store = root / "store" / "index.html"
            if store.is_file():
                pg = b.new_page(viewport={"width": 1100, "height": 1400})
                pg.goto(store.as_uri())
                pg.wait_for_timeout(800)
                _shot(pg, shots / "4_store.png", ev, "store page")
        finally:
            b.close()
    cap = root / "store" / "capsule.png"
    if cap.is_file():
        ev["images"].append(("capsule image", str(cap)))
    return ev


def _shot(pg, path: Path, ev: dict, label: str) -> None:
    try:
        pg.screenshot(path=str(path))
        ev["images"].append((label, str(path)))
    except Exception as e:  # noqa: BLE001
        ev["errors"].append(f"screenshot {label}: {e}"[:160])


def _parts(tag: str, ev: dict) -> list[dict]:
    out = [{"type": "text", "text": f"=== Game {tag} ===\nREADME start:\n{ev['readme']}\n\nFiles: {', '.join(ev['files'][:40])}\n"
                                    f"Page errors: {ev['errors'][:5] or 'none'}"}]
    for label, path in ev["images"]:
        out.append({"type": "text", "text": f"Game {tag}: {label}"})
        data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
        out.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}})
    return out


def judge_pair(llm, request: str, a: dict, b: dict) -> dict:
    content = [{"type": "text", "text": RUBRIC.format(request=request)}] + _parts("A", a) + _parts("B", b) + \
              [{"type": "text", "text": "Now answer with the JSON only."}]
    text = llm.chat([{"role": "user", "content": content}]).text
    m = re.search(r"\{.*\}", text, re.S)
    try:
        v = json.loads(m.group(0)) if m else {}
    except ValueError:
        v = {}
    v["raw"] = text[-600:]
    return v


def _total(s: dict | None) -> float:
    return sum(float(s.get(k, 0)) for k in ("visuals", "game_feel", "completeness", "polish")) if isinstance(s, dict) else 0.0


def summarize(rows: list[dict], judge: str) -> str:
    names = sorted({r["x"] for r in rows} | {r["y"] for r in rows})
    wins = {n: [0, 0, 0] for n in names}   # win, tie, loss
    score: dict[str, list[float]] = {n: [] for n in names}
    lines = [f"teams judge: {len(rows)} pairs, each judged in both orders; judge {judge}",
             "pair: verdict (A first | B first)"]
    for r in rows:
        v1, v2 = r["xy"].get("better"), r["yx"].get("better")
        first = {"A": r["x"], "B": r["y"]}.get(v1, "tie")
        second = {"A": r["y"], "B": r["x"]}.get(v2, "tie")
        won = first if first == second and first != "tie" else "tie"
        if won == "tie":
            wins[r["x"]][1] += 1
            wins[r["y"]][1] += 1
        else:
            lost = r["y"] if won == r["x"] else r["x"]
            wins[won][0] += 1
            wins[lost][2] += 1
        score[r["x"]] += [_total(r["xy"].get("A")), _total(r["yx"].get("B"))]
        score[r["y"]] += [_total(r["xy"].get("B")), _total(r["yx"].get("A"))]
        lines.append(f"  {r['x']} vs {r['y']}: {won} ({first} | {second})")
    lines.append("per build: wins-ties-losses | mean rubric total (of 40)")
    for n in sorted(names, key=lambda n: (-wins[n][0], wins[n][2])):
        s = score[n]
        lines.append(f"  {n:34s} {wins[n][0]}-{wins[n][1]}-{wins[n][2]} | {sum(s) / max(1, len(s)):.1f}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--builds", help="a folder of builds (teams_builds/ from a teams.py --set open run)")
    ap.add_argument("--ref", action="append", default=[], help="NAME=PATH: another build to compare (e.g. a reference made outside the harness)")
    ap.add_argument("--task", default="open_game", help="the request the builds answer (open_game or open_game_b)")
    ap.add_argument("--judge", default="strong", help="the models: entry that judges (default strong)")
    ap.add_argument("--config")
    ap.add_argument("--offline", action="store_true")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    out = _out.Out.of(a)
    if a.offline:
        src = out.read(RAW)
        if not src.is_file():
            print(f"no saved verdicts at {src}")
            return 2
        saved = json.loads(src.read_text(encoding="utf-8"))
        print(summarize(saved["rows"], saved["judge"]))
        return 0
    builds: dict[str, Path] = {}
    if a.builds:
        for d in sorted(Path(a.builds).iterdir()):
            if d.is_dir() and d.name.startswith(a.task.removesuffix("_b")):
                builds[d.name] = d
    for r in a.ref:
        n, _, p = r.partition("=")
        builds[n] = Path(p)
    if len(builds) < 2:
        raise SystemExit(f"need two or more builds, found {list(builds)}")
    from jevh.config import load_config
    from jevh.llm import make_llm
    from jevh.personas import load_personas
    cfg = load_config(a.config) if a.config else load_config()
    personas = load_personas(cfg.personas_dirs)   # (as the harness does: the default persona's model, models.<judge> over it)
    persona = personas.get(cfg.default_persona) or next(iter(personas.values()))
    block = {**{k: v for k, v in persona.model.items() if k != "fallback"}, **(cfg.models.get(a.judge) or {})}
    llm = make_llm(block, cfg.providers)
    req_file = HERE / "teams_cases" / "open_game" / ("request_b.txt" if a.task.endswith("_b") else "request.txt")
    request = req_file.read_text(encoding="utf-8").replace("{folder}", "the project folder").strip()
    shots = Path(tempfile.mkdtemp(prefix="teams-judge-"))
    ev = {}
    for n, p in builds.items():
        print(f"capturing {n} ...", flush=True)
        ev[n] = capture(p, shots / n)
    rows = []
    for x, y in itertools.combinations(sorted(builds), 2):
        print(f"judging {x} vs {y} ...", flush=True)
        rows.append({"x": x, "y": y, "xy": judge_pair(llm, request, ev[x], ev[y]), "yx": judge_pair(llm, request, ev[y], ev[x])})
    judge = f"{a.judge} ({getattr(llm, 'name', '?')})"
    out.write(RAW).write_text(json.dumps({"rows": rows, "judge": judge, "shots": str(shots)}, indent=1), encoding="utf-8")
    print("\n" + summarize(rows, judge))
    print(f"\nscreenshots: {shots}\nraw verdicts: {out.where(out.write(RAW))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
