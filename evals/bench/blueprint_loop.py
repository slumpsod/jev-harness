"""Does a team that repeats (a loop from its reviewer back to its lead) end with better work, and does it stop when it is good?

    python evals/bench/blueprint_loop.py --url http://127.0.0.1:8093/v1        # the check at the end against a loop, 3 times each
    python evals/bench/blueprint_loop.py --holdout                             # other work, not tuned to
    python evals/bench/blueprint_loop.py --offline                             # re-sweep the committed raw results

Needs a running model server; designed for Qwen4-35B-A3B on Strata with 4 slots. Like blueprint_parallel.py it uses the server
as it is, begins only when it is idle, needs no Jev, and works in a throwaway workspace.

A lead, two builders side by side, a reviewer. What the lead and the builders do the first time is given, not made, so that every
run begins at the same point: `faulty` (mistakes of the kind a real first pass leaves: odd cases wrong, a function missing, a file
half done) or `fine` (all of it right, and plain). Everything after that is the real model through the real code.
  check - what a team had before 2026-12-22: the drawn order, then the check, and one assistant redone if it finds something;
  loop  - the reviewer sends it back to the lead, at most 3 passes, no check.
Scored by code: hidden checks on every function, and the notes. Reported: checks right at the end (and at the start), passes, whether
the run says it passed, time. Wrong if: on `faulty` loop ends with fewer checks right than check; on `fine` it does not stop after
the first pass (a review that is never satisfied wastes the team's time) or breaks what worked; or it says "passed" over work the
hidden checks fail.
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

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]   # (this folder's calendar.py is not the stdlib's)
sys.path[:0] = [str(ROOT), str(ROOT / "evals")]

import _out  # noqa: E402
from jevh import blueprint, context  # noqa: E402
from jevh.config import load_config  # noqa: E402
from jevh.orchestrator import Harness, TurnResult  # noqa: E402
from bench.blueprint_parallel import _agent, set_up, wait_idle  # noqa: E402
from bench.blueprint_shares import GRIDS, LISTS, MONEY, TEXTS, score  # noqa: E402

RAW, SUMMARY = HERE / "blueprint_loop_raw.json", HERE / "blueprint_loop_summary.txt"

MONEY_OK = '''from decimal import Decimal, ROUND_HALF_UP


def cents(s):
    return int(Decimal(s.replace("$", "").replace(",", "")) * 100)


def fmt(c):
    sign = "-" if c < 0 else ""
    c = abs(c)
    return f"{sign}${c // 100:,}.{c % 100:02d}"


def split(c, n):
    each, more = divmod(c, n)
    return [each + 1] * more + [each] * (n - more)


def change(c):
    out = {}
    for coin in (25, 10, 5, 1):
        if c // coin:
            out[coin] = c // coin
        c %= coin
    return out


def discount(c, pct):
    return int((Decimal(c) * (100 - Decimal(str(pct))) / 100).quantize(Decimal(1), ROUND_HALF_UP))
'''
MONEY_BAD = MONEY_OK.replace('int(Decimal(s.replace("$", "").replace(",", "")) * 100)', 'int(float(s.replace("$", "").replace(",", "")) * 100)') \
    .replace('''    sign = "-" if c < 0 else ""
    c = abs(c)
    return f"{sign}${c''', '''    return f"${c''').replace("[each + 1] * more + [each] * (n - more)", "[each] * (n - more) + [each + 1] * more") \
    .split("\n\ndef discount")[0] + "\n"
TEXTS_OK = '''import re


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def wrap(s, n):
    lines = []
    for word in s.split():
        if lines and len(lines[-1]) + 1 + len(word) <= n:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


def initials(name):
    return "".join(w[0].upper() for w in name.split())


def count_words(s):
    out = {}
    for w in re.findall(r"[a-z]+", s.lower()):
        out[w] = out.get(w, 0) + 1
    return out


def is_palindrome(s):
    t = [c for c in s.lower() if c.isalnum()]
    return t == t[::-1]
'''
TEXTS_BAD = TEXTS_OK.replace('.strip("-")', "").replace('re.findall(r"[a-z]+", s.lower())', "s.lower().split()").replace("+ 1 + len(word)", "+ len(word)")
GRIDS_OK = '''def rotate(g):
    return [list(r) for r in zip(*g[::-1])]


def transpose(g):
    return [list(r) for r in zip(*g)]


def spiral(g):
    g, out = [list(r) for r in g], []
    while g:
        out += g.pop(0)
        g = [list(r) for r in zip(*g)][::-1]
    return out


def neighbours(g, r, c):
    return [g[i][j] for i in range(r - 1, r + 2) for j in range(c - 1, c + 2)
            if (i, j) != (r, c) and 0 <= i < len(g) and 0 <= j < len(g[0])]


def life(g):
    out = []
    for r, row in enumerate(g):
        out.append([])
        for c, v in enumerate(row):
            n = sum(neighbours(g, r, c))
            out[-1].append(1 if n == 3 or (v and n == 2) else 0)
    return out
'''
GRIDS_BAD = GRIDS_OK.replace("zip(*g[::-1])", "zip(*g)").replace(" and 0 <= i < len(g) and 0 <= j < len(g[0])", " and i < len(g) and j < len(g[0])") \
    .replace("n == 3 or (v and n == 2)", "n == 3")
LISTS_OK = '''def chunks(xs, n):
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def flatten(xs):
    out = []
    for x in xs:
        out += flatten(x) if isinstance(x, list) else [x]
    return out


def unique(xs):
    return list(dict.fromkeys(xs))


def runs(xs):
    out = []
    for x in xs:
        if out and out[-1][0] == x:
            out[-1] = (x, out[-1][1] + 1)
        else:
            out.append((x, 1))
    return out


def merge(a, b):
    return sorted(a + b)
'''
LISTS_BAD = LISTS_OK.replace("out += flatten(x) if", "out += x if").replace("list(dict.fromkeys(xs))", "sorted(set(xs))").split("\n\ndef merge")[0] + "\n"

NOTE = lambda funcs: "\n".join(f"- {d}. Example: `{c.split(' and ')[0]}`" for d, c in funcs) + "\n"  # noqa: E731


def _case(name, split, start, mods, files):
    spec = "\n".join(f"{m}.py:\n" + "\n".join(f"- {d}" for d, _ in fs) for m, fs in mods.items())
    given = {}
    for m, fs in mods.items():
        given[m] = {f"{m}.py": files[m], f"{m}.md": NOTE(fs if start == "fine" else fs[:2])}
    return {"name": name, "split": split, "start": start, "mods": mods, "given": given, "seconds": 900,
            "request": "Make a small Python toolkit in the team folder: these modules, standard library only, with exactly these functions, "
                       f"right for odd input too:\n\n{spec}\n\nAnd for each module NAME a NAME.md: every function, what it does and one example.",
            "nodes": [_agent("lead", "Lead", "Say in a few lines who does what: " + " and ".join(f"{m.title()} makes {m}.py and {m}.md" for m in mods) + ". Write no code."),
                      *[_agent(m, m.title(), f"Make {m}.py and {m}.md in the team folder, as the request says, and try every function.") for m in mods],
                      _agent("review", "Review", "Review what the team made against the request: read it, run every function with ordinary and odd input, "
                             "and read the notes. Change nothing yourself.")],
            "edges": [e for m in mods for e in ({"from": "lead", "to": m}, {"from": m, "to": "review"})]}


CASES = [_case("toolkit_faulty", "main", "faulty", {"money": MONEY[:5], "texts": TEXTS[:5]}, {"money": MONEY_BAD, "texts": TEXTS_BAD}),
         _case("toolkit_fine", "main", "fine", {"money": MONEY[:5], "texts": TEXTS[:5]}, {"money": MONEY_OK, "texts": TEXTS_OK}),
         _case("grids_faulty", "held", "faulty", {"grids": GRIDS[:5], "lists": LISTS[:5]}, {"grids": GRIDS_BAD, "lists": LISTS_BAD}),
         _case("grids_fine", "held", "fine", {"grids": GRIDS[:5], "lists": LISTS[:5]}, {"grids": GRIDS_OK, "lists": LISTS_OK})]


def points(team: Path, case: dict) -> tuple[int, int]:
    """Checks right and how many there are: every function, and each module's notes name every function."""
    right, total, _, _ = score(team, case)
    notes = 0
    for m, fs in case["mods"].items():
        p = team / f"{m}.md"
        text = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        notes += all(d.split("(")[0] in text for d, _ in fs)
    return right + notes, total + len(case["mods"])


def team_run(cfg, case: dict, arm: str, model: str) -> dict:
    given, lock, began = {n["title"]: n["id"] for n in case["nodes"] if n["id"] != "review"}, threading.Lock(), []

    class Given(Harness):
        """The first turn of the lead and of each builder is given: their files are put in the team folder."""

        def turn(self, prompt, *a, **kw):
            m = re.search(r"Your part in the workflow \(([^)]+)\)", prompt)
            with lock:
                nid = given.pop(m[1], None) if m else None
            if nid is None:
                return super().turn(prompt, *a, **kw)
            team = blueprint._team_dir(self)
            for f, text in case["given"].get(nid, {}).items():
                (team / f).write_text(text, encoding="utf-8")
            began.append(nid)
            files = " and ".join(case["given"].get(nid, {}))
            return TurnResult(persona="daily_assistant", artifacts=[], answer=f"I made {files} and tried the functions." if files else case["nodes"][0]["desc"].split(": ", 1)[1], tasks=[])

    bps, steps, t0 = blueprint.Blueprints(cfg.workspace / "blueprint.db"), [], time.time()
    try:
        opts = {"parallel": 4, "check": arm == "check", **({"loop": {"from": "review", "to": "lead", "passes": 3}} if arm == "loop" else {})}
        bp = bps.save(f"{case['name']} {arm}", case["nodes"], case["edges"], options=opts)
        out = blueprint.run_blueprint(bp, case["request"], bps.get, lambda oe: Given(cfg, on_event=oe, model_override=f"bench:{model}"), threading.Event(),
                                      case["seconds"], on_step=lambda s: steps.append(s) if s["status"] != "running" else None,
                                      cfg={**bps.cfg, "timeout_minutes": case["seconds"] / 60})
    finally:
        bps.close()
    right, total = points(cfg.workspace / "sessions" / out["session"] / "team", case)
    loop, check = out.get("loop") or {}, out.get("check") or {}
    said = loop.get("verdict") == "pass" if arm == "loop" else str(check.get("verdict")).lower() == "pass"
    return {"case": case["name"], "start": case["start"], "arm": arm, "status": out["status"], "given": len(began), "right": right, "total": total,
            "passes": loop.get("passes", 1), "said_passed": said, "turns": len(steps) - len(began), "seconds": round(time.time() - t0, 1),
            "steps": [{k: s.get(k) for k in ("id", "status", "pass", "seconds")} for s in steps], "answer": (out["answer"] or "")[-1500:], "error": out.get("error") or ""}


def at_start(case: dict, tmp: Path) -> tuple[int, int]:
    d = tmp / f"start-{case['name']}"
    d.mkdir(parents=True)
    for files in case["given"].values():
        for f, text in files.items():
            (d / f).write_text(text, encoding="utf-8")
    return points(d, case)


def summarize(saved: dict) -> str:
    out = [f"{saved['model']}, {saved['slots']} slots, {saved['repeat']} repeats{', held-out work' if saved['holdout'] else ''}"]
    med = lambda xs: statistics.median(xs) if xs else 0  # noqa: E731
    for name in dict.fromkeys(r["case"] for r in saved["rows"]):
        out.append(f"{name}: {saved['at_start'][name][0]}/{saved['at_start'][name][1]} right after the first pass")
        for arm in ("check", "loop"):
            rs = [r for r in saved["rows"] if r["arm"] == arm and r["case"] == name]
            if rs:
                wrong = sum(r["said_passed"] and r["right"] < r["total"] for r in rs)
                out.append(f"  {arm}: {sum(r['right'] for r in rs)}/{sum(r['total'] for r in rs)} right at the end, all right {sum(r['right'] == r['total'] for r in rs)}/{len(rs)} runs, "
                           f"said passed {sum(r['said_passed'] for r in rs)}/{len(rs)} (wrongly {wrong}), passes {', '.join(str(r['passes']) for r in rs)}, "
                           f"model turns {med([r['turns'] for r in rs]):.0f}, median {med([r['seconds'] for r in rs]):.0f} s")
    out += [f"  not all right: {r['case']} {r['arm']} {r['right']}/{r['total']}, {r['passes']} passes, {r['status']} {r['error']}"
            for r in saved["rows"] if r["right"] < r["total"] or r["status"] != "ok"]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", help="the model server (default: the config's strong model's)")
    ap.add_argument("--model", help="the model's name (default: what the server says it is)")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--holdout", action="store_true", help="the held-out work instead of the main one")
    ap.add_argument("--case", help="only the cases whose name has this in it")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    out = _out.Out.of(a)
    raw, summary = (p.with_name(p.name.replace("loop_", "loop_holdout_")) if a.holdout else p for p in (RAW, SUMMARY))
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
    if not model or not wait_idle(root, 5):
        print(f"{url} does not say its model (pass --model), or is busy with something else: not starting")
        return 2
    set_up(cfg, url)
    cases = [c for c in CASES if (c["split"] == "held") == a.holdout and (a.case or "") in c["name"]]
    rows: list[dict] = []
    try:
        start = {c["name"]: at_start(c, cfg.workspace.parent) for c in cases}
        for i in range(a.repeat):
            for case in cases:
                for arm in ("check", "loop") if i % 2 == 0 else ("loop", "check"):      # (drift hits both alike)
                    wait_idle(root)
                    rows.append(team_run(cfg, case, arm, model))
                    r = rows[-1]
                    print(f"{case['name']} {arm} #{i + 1}: {start[case['name']][0]} -> {r['right']}/{r['total']}, {r['passes']} passes, said passed {r['said_passed']}, "
                          f"{r['turns']} turns, {r['seconds']} s, {r['status']} {r['error']}", flush=True)
    finally:
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    saved = {"model": model, "slots": props.get("slots") or 0, "repeat": a.repeat, "holdout": a.holdout, "at_start": start, "rows": rows}
    text = summarize(saved)
    print("\n" + text)
    out.write(raw).write_text(json.dumps(saved, indent=1), encoding="utf-8")
    out.write(summary).write_text(text + "\n", encoding="utf-8")
    print(f"\nraw results: {out.where(out.write(raw))}")
    got = {arm: sum(r["right"] for r in rows if r["arm"] == arm) for arm in ("check", "loop")}
    return 0 if got["loop"] >= got["check"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
