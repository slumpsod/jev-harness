"""Do assistants who work at the same time get enough of the team's time, and does more of the work get done for it?

    python evals/bench/blueprint_shares.py --url http://127.0.0.1:8093/v1       # old shares against new, 3 times each
    python evals/bench/blueprint_shares.py --holdout                            # another team, not tuned to
    python evals/bench/blueprint_shares.py --offline                            # re-sweep the committed raw results
    python evals/bench/blueprint_shares.py --table                              # only the shares, no model

Needs a running model server; designed for Qwen4-35B-A3B on Strata with 4 slots. Like blueprint_parallel.py it uses the
server as it is, begins only when it is idle, needs no Jev, and works in a throwaway workspace.

A team with a short limit: the parts side by side (each a Python module, its tests and its notes), then one who joins them.
  old - the shares before 2026-12-22: every node not finished counts as a turn of its own, so four parts at once are told
        to be done in about a quarter of the time;
  new - what blueprint.py does now: work done side by side counts once.
Scored by code: hidden checks on every function, whether each part's tests pass and name every function, whether its notes
do, and the joined file. Reported: checks right, parts that ran into their
deadline, the time the parts were told, the run's time. Wrong if: new gets fewer checks right than old, or the last one
(the joiner) is left without time for its work. `--table` also prints teams that work one at a time: nothing may differ.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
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
from jevh.orchestrator import Harness  # noqa: E402
from bench.blueprint_parallel import _agent, set_up, wait_idle  # noqa: E402

RAW, SUMMARY = HERE / "blueprint_shares_raw.json", HERE / "blueprint_shares_summary.txt"

# module -> [(what the function does, a check that must be true)]
TEXTS = [("slug(s): lower case, every run of characters that are not a-z or 0-9 becomes one '-', none at the ends", "slug('  Hi, You & Me! ') == 'hi-you-me'"),
         ("wrap(s, n): a list of lines of at most n characters, broken at spaces, words never split", "wrap('aa bb cc dd', 5) == ['aa bb', 'cc dd']"),
         ("initials(name): the first letter of each word, upper case, joined", "initials('ada king lovelace') == 'AKL'"),
         ("count_words(s): a dict of lower-case word to how often it is there (a word is a run of letters)", "count_words('A b, a. B a') == {'a': 3, 'b': 2}"),
         ("is_palindrome(s): only letters and digits count, case does not", "is_palindrome('No lemon, no melon') and not is_palindrome('ab')"),
         ("caesar(s, k): shift letters k places round the alphabet, keep case and all else", "caesar('xyz ABC!', 3) == 'abc DEF!'"),
         ("squeeze(s): every run of the same character becomes one", "squeeze('aabbbc  d') == 'abc d'"),
         ("title_case(s): every word capitalised but a, an, the, of, and unless first", "title_case('the lord of the rings') == 'The Lord of the Rings'")]
NUMS = [("primes(n): the primes below n", "primes(20) == [2, 3, 5, 7, 11, 13, 17, 19]"), ("gcd_all(xs): the greatest common divisor of a list", "gcd_all([12, 18, 30]) == 6"),
        ("to_roman(n): 1 to 3999 as a Roman numeral", "to_roman(1994) == 'MCMXCIV'"), ("from_roman(s): the number", "from_roman('MCMXCIV') == 1994"),
        ("digits_sum(n): add the digits, a minus sign ignored", "digits_sum(-1234) == 10"), ("factors(n): the prime factors in order, repeated", "factors(360) == [2, 2, 2, 3, 3, 5]"),
        ("median(xs): the middle value, or the mean of the two middle ones", "median([5, 1, 3]) == 3 and median([1, 2, 3, 10]) == 2.5"),
        ("to_base(n, b): n >= 0 written in base b (2 to 16), lower-case digits", "to_base(255, 16) == 'ff' and to_base(0, 2) == '0'")]
GRIDS = [("rotate(g): a list of rows turned clockwise", "rotate([[1, 2], [3, 4]]) == [[3, 1], [4, 2]]"), ("transpose(g): rows become columns", "transpose([[1, 2, 3], [4, 5, 6]]) == [[1, 4], [2, 5], [3, 6]]"),
         ("spiral(g): the values clockwise from the top left, inwards", "spiral([[1, 2, 3], [4, 5, 6], [7, 8, 9]]) == [1, 2, 3, 6, 9, 8, 7, 4, 5]"),
         ("neighbours(g, r, c): the up to 8 values around a cell, row by row", "neighbours([[1, 2, 3], [4, 5, 6], [7, 8, 9]], 0, 0) == [2, 4, 5]"),
         ("life(g): one step of Conway's Game of Life on 0/1 rows, outside is dead", "life([[0, 1, 0], [0, 1, 0], [0, 1, 0]]) == [[0, 0, 0], [1, 1, 1], [0, 0, 0]]"),
         ("flood(g, r, c, v): a copy with the area of equal values touching (r, c), up down left right, set to v", "flood([[1, 1, 0], [0, 1, 0]], 0, 0, 7) == [[7, 7, 0], [0, 7, 0]]"),
         ("shortest(g): fewest steps from the top left to the bottom right of 0 (free) and 1 (wall), -1 if there is no way", "shortest([[0, 1, 0], [0, 0, 0], [1, 1, 0]]) == 4 and shortest([[0, 1], [1, 0]]) == -1"),
         ("islands(g): how many areas of 1 there are, joined up down left right", "islands([[1, 0, 1], [1, 0, 0], [0, 0, 1]]) == 3")]
LISTS = [("chunks(xs, n): lists of n in order, the last may be shorter", "chunks([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]"), ("flatten(xs): lists inside lists, any depth, as one list", "flatten([1, [2, [3, []]], 4]) == [1, 2, 3, 4]"),
         ("unique(xs): repeats dropped, the first of each kept in order", "unique([3, 1, 3, 2, 1]) == [3, 1, 2]"), ("runs(xs): (value, how many in a row) pairs", "runs([1, 1, 2, 1]) == [(1, 2), (2, 1), (1, 1)]"),
         ("merge(a, b): two sorted lists as one sorted list", "merge([1, 4], [2, 3, 5]) == [1, 2, 3, 4, 5]"), ("rotate_left(xs, k): k places, k may be larger than the list", "rotate_left([1, 2, 3], 4) == [2, 3, 1]"),
         ("top(xs, n): the n most frequent values, ties by first seen", "top([2, 1, 1, 3, 2], 2) == [2, 1]"),
         ("spans(ps): overlapping or touching (start, end) pairs joined, sorted", "spans([(5, 7), (1, 3), (3, 4)]) == [(1, 4), (5, 7)]")]
MONEY = [("cents(s): '$1,234.50' to 123450, no float errors", "cents('$1,234.50') == 123450 and cents('$0.07') == 7"), ("fmt(c): cents to '$1,234.50', minus in front", "fmt(123450) == '$1,234.50' and fmt(-5) == '-$0.05'"),
         ("split(c, n): n amounts that add up to c, the larger ones first, at most 1 apart", "split(100, 3) == [34, 33, 33]"), ("change(c): fewest coins of 25, 10, 5, 1 as a dict without zeros", "change(41) == {25: 1, 10: 1, 5: 1, 1: 1}"),
         ("discount(c, pct): c less pct percent, rounded half up", "discount(999, 10) == 899"), ("compound(c, pct, years): yearly interest, rounded once at the end", "compound(10000, 5, 2) == 11025"),
         ("total(items): items are (cents, count) pairs", "total([(250, 2), (99, 1)]) == 599"), ("cheapest(d): the name with the lowest price, ties by name", "cheapest({'b': 5, 'a': 5, 'c': 9}) == 'a'")]


def _module(name, funcs, **kw):
    body = "\n".join(f"- {d}" for d, _ in funcs)
    return {**_agent(name, name.title(), f"In the team folder write {name}.py with exactly these functions, standard library only:\n{body}\n"
                     f"Then test_{name}.py with at least four cases for each function (odd ones too), run it, and fix what fails. Then {name}.md: "
                     "for each function what it does, an example and its limits."), **kw}


JOIN = "In the team folder write kit.py: it imports every function of the team's modules ({mods}) so that `import kit; kit.NAME(...)` " \
       "works for each, and has COUNT, how many functions that is. Run it once. If a module is missing a function its part asked for, add it."


def _case(name, split, mods, seconds, **weights):
    nodes = [_module(m, f, **({"weight": weights[m]} if m in weights else {})) for m, f in mods.items()]
    join = _agent("join", "Joiner", JOIN.format(mods=", ".join(mods)))
    return {"name": name, "split": split, "mods": mods, "seconds": seconds, "nodes": [*nodes, join],
            "edges": [{"from": m, "to": "join"} for m in mods], "request": "Make a small, correct Python toolkit, one module each, then join them."}


CASES = [_case("four_modules", "main", {"texts": TEXTS, "nums": NUMS, "grids": GRIDS, "lists": LISTS}, 240),
         _case("three_modules_one_heavy", "held", {"money": MONEY, "shapes": GRIDS[2:], "words": TEXTS[:6] + LISTS[:2]}, 240, shapes=2)]


def old_share(self, nid=None):
    now = time.time()
    left = self.t_start + float(self.cfg["timeout_minutes"]) * 60 - now
    wt = lambda n: float(self.nodes[n].get("weight", 1)) if n in self.nodes else 1.0  # noqa: E731
    todo = sum(wt(n) for n in self.seq if n not in self.answers) + (1 if self.opts["check"] and self.depth == 0 else 0)
    share = left * max((wt(nid) if nid is not None else 1.0) / max(1.0, todo), blueprint.SHARE_FLOOR)
    return now + max(60.0, min(left - blueprint.SHARE_RESERVE, share))


NEW = blueprint._Run.share


def table() -> str:
    """What each node of a 100-minute team is told when its turn comes, old and new, if each uses all it is told."""
    fan = lambda k: ([_agent("plan", "Plan", "plan")] + [_agent(f"p{i}", f"Part {i}", "part") for i in range(k)] + [_agent("fin", "Finish", "finish")],  # noqa: E731
                     [{"from": "plan", "to": f"p{i}"} for i in range(k)] + [{"from": f"p{i}", "to": "fin"} for i in range(k)])
    out = ["100 minutes, no check: the plan's / each part's / the finisher's minutes, old -> new"]
    for k, width in ((4, 4), (8, 8), (8, 4), (3, 2), (4, 1)):
        nodes, edges = fan(k)
        got = {}
        for arm, fn in (("old", old_share), ("new", NEW)):
            r = blueprint._Run({"nodes": nodes, "edges": edges, "options": {"parallel": width, "check": False}}, "", None, None, lambda: None,
                               threading.Event(), {"timeout_minutes": 100}, None, 0, threading.Event(), time.time(), None)
            mins, used = [], 0.0
            for wave in [["plan"], *[[f"p{i}" for i in range(k)][j:j + width] for j in range(0, k, width)], ["fin"]]:
                r.t_start = time.time() - used * 60
                m = max((fn(r, n) - time.time()) / 60 for n in wave)
                mins.append(m)
                used += m
                r.answers.update({n: "x" for n in wave})
            got[arm] = " / ".join([f"{mins[0]:.0f}", ",".join(f"{m:.0f}" for m in mins[1:-1]), f"{mins[-1]:.0f}"])
        out.append(f"  {k} parts, {width} at once: {got['old']}  ->  {got['new']}")
    return "\n".join(out)


def score(team: Path, case: dict) -> tuple[int, int, int, bool]:
    code = "import json,sys,importlib\nsys.path.insert(0,'.')\nn=0\nfor m,cs in json.loads(sys.stdin.read()).items():\n" \
           "  for c in cs:\n    try: n+=bool(eval(c,dict(vars(importlib.import_module(m)))))\n    except Exception: pass\nprint('SCORE',n)"
    checks = {m: [c for _, c in fs] for m, fs in case["mods"].items()}
    total = sum(map(len, checks.values()))

    def run(ch):
        try:
            p = subprocess.run([sys.executable, "-c", code], input=json.dumps(ch), capture_output=True, text=True, cwd=team, timeout=30)
            return int(p.stdout.rsplit("SCORE", 1)[1])
        except Exception:  # noqa: BLE001 - nothing importable, or it hangs: none right
            return 0
    whole = 0          # (the tests and the notes each part was asked for: what a part short of time leaves out)
    for m, fs in case["mods"].items():
        names = [d.split("(")[0] for d, _ in fs]
        has = lambda f: (t := (team / f).read_text(encoding="utf-8", errors="replace") if (team / f).is_file() else "") and all(n in t for n in names)  # noqa: E731
        try:
            whole += bool(has(f"test_{m}.py")) and subprocess.run([sys.executable, f"test_{m}.py"], capture_output=True, cwd=team, timeout=30).returncode == 0
        except subprocess.TimeoutExpired:
            pass
        whole += bool(has(f"{m}.md"))
    # (module by module: one that hangs as it is imported loses its own checks, not everybody's)
    return sum(run({m: ch}) for m, ch in checks.items()), total, whole, run({"kit": [c for cs in checks.values() for c in cs] + [f"COUNT == {total}"]}) == total + 1


def team_run(cfg, case: dict, arm: str, make) -> dict:
    blueprint._Run.share = old_share if arm == "old" else NEW
    bps = blueprint.Blueprints(cfg.workspace / "blueprint.db")
    told, steps, t0 = {}, {}, time.time()
    inner = blueprint._Run.share

    def noted(self, nid=None):
        d = inner(self, nid)
        told[nid] = round(d - time.time())
        return d
    blueprint._Run.share = noted
    try:
        bp = bps.save(f"{case['name']} {arm}", case["nodes"], case["edges"], options={"parallel": 4, "check": False})
        out = blueprint.run_blueprint(bp, case["request"], bps.get, make, threading.Event(), case["seconds"],
                                      on_step=lambda s: steps.__setitem__(s["id"], s), cfg={**bps.cfg, "timeout_minutes": case["seconds"] / 60})
    finally:
        blueprint._Run.share = NEW
        bps.close()
    right, total, whole, joined = score(cfg.workspace / "sessions" / out["session"] / "team", case)
    cut = [n for n, s in steps.items() if "reached its time limit" in (s.get("answer") or "")]
    return {"case": case["name"], "arm": arm, "status": out["status"], "right": right, "total": total, "whole": whole, "parts": len(case["mods"]), "joined": joined, "told": told, "cut": cut,
            "took": {n: s.get("seconds") for n, s in steps.items()}, "seconds": round(time.time() - t0, 1)}


def summarize(saved: dict) -> str:
    out = [f"{saved['model']}, {saved['slots']} slots, {saved['repeat']} repeats{', held-out team' if saved['holdout'] else ''}"]
    for arm in ("old", "new"):
        rs = [r for r in saved["rows"] if r["arm"] == arm]
        if rs:
            parts = [n for n in rs[0]["told"] if n != "join"]
            med = lambda xs: statistics.median(xs) if xs else 0  # noqa: E731
            out.append(f"  {arm}: checks {sum(r['right'] for r in rs)}/{sum(r['total'] for r in rs)}, tests and notes complete {sum(r['whole'] for r in rs)}/{sum(2 * r['parts'] for r in rs)}, joined file right {sum(r['joined'] for r in rs)}/{len(rs)}, "
                       f"parts cut off {sum(n in r['cut'] for r in rs for n in parts)}/{len(parts) * len(rs)}, joiner cut off {sum('join' in r['cut'] for r in rs)}/{len(rs)}, "
                       f"a part was told {med([r['told'][n] for r in rs for n in parts]):.0f} s, the joiner {med([r['told'].get('join', 0) for r in rs]):.0f} s, "
                       f"run median {med([r['seconds'] for r in rs]):.0f} s")
    out += [f"  not all right: {r['arm']} {r['right']}/{r['total']}, tests and notes {r['whole']}/{2 * r['parts']}, joined {r['joined']}, cut off: {', '.join(r['cut']) or 'none'}"
            for r in saved["rows"] if r["right"] < r["total"] or r["whole"] < 2 * r["parts"] or not r["joined"]]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", help="the model server (default: the config's strong model's)")
    ap.add_argument("--model", help="the model's name (default: what the server says it is)")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--holdout", action="store_true", help="the held-out team instead of the main one")
    ap.add_argument("--seconds", type=float, help="the team's limit (default: the case's own)")
    ap.add_argument("--table", action="store_true", help="only print the shares, old and new (no model)")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    if a.table:
        print(table())
        return 0
    out = _out.Out.of(a)
    raw, summary = (p.with_name(p.name.replace("shares_", "shares_holdout_")) if a.holdout else p for p in (RAW, SUMMARY))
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
    make = lambda oe: Harness(cfg, on_event=oe, model_override=f"bench:{model}")  # noqa: E731
    rows: list[dict] = []
    try:
        for i in range(a.repeat):
            for case in [c for c in CASES if (c["split"] == "held") == a.holdout]:
                for arm in ("old", "new") if i % 2 == 0 else ("new", "old"):      # (drift hits both alike)
                    wait_idle(root)
                    rows.append(team_run(cfg, {**case, "seconds": a.seconds or case["seconds"]}, arm, make))
                    r = rows[-1]
                    print(f"{case['name']} {arm} #{i + 1}: {r['right']}/{r['total']}, tests+notes {r['whole']}/{2 * r['parts']}, joined {r['joined']}, cut {r['cut']}, told {r['told']}, took {r['took']}, {r['seconds']} s", flush=True)
    finally:
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    saved = {"model": model, "slots": props.get("slots") or 0, "repeat": a.repeat, "holdout": a.holdout, "rows": rows}
    text = summarize(saved)
    print("\n" + text)
    out.write(raw).write_text(json.dumps(saved, indent=1), encoding="utf-8")
    out.write(summary).write_text(text + "\n", encoding="utf-8")
    print(f"\nraw results: {out.where(out.write(raw))}")
    got = {arm: sum(r["right"] for r in rows if r["arm"] == arm) for arm in ("old", "new")}
    return 0 if got["new"] >= got["old"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
