"""Do 4 and 8 Blueprint assistants really work at the same time, on a live model server with fewer slots than that?

    python evals/bench/blueprint_parallel.py --url http://127.0.0.1:8093/v1     # both stages, 2 times each
    python evals/bench/blueprint_parallel.py --stage queue --repeat 3           # only the waiting-in-line stage
    python evals/bench/blueprint_parallel.py --holdout                          # the held-out team (not tuned to)
    python evals/bench/blueprint_parallel.py --offline                          # re-sweep the committed raw results

Needs: a running llama.cpp or Strata server (one that answers /props and /slots), or any OpenAI-compatible one for the
team stage. Designed for Qwen4-35B-A3B on Strata with 4 slots. It uses the server as it is: it never starts, stops or
swaps one, and it does not begin while the server is busy with something else. No Jev is needed (jev.mode none).
Everything is written to a throwaway workspace.

  queue - every slot is kept busy with a long reply, then as many short requests again join the line, through the
          harness's own client. Old (the client before 2026-12-21: 30 s of silence and it gives up) against new (it asks
          whether every slot is busy, and keeps its place). Wrong if: any `new` request fails, or `old` never does (then
          the fix is not needed: the replies were too short, raise --hold).
  team  - blueprint.run_blueprint with real Harnesses: 8 assistants with no wires between them (held out: 6, then one
          that joins their work), each making a file code can score, at parallel 1, 2, 4 and 8. Reported per arm: teams
          right, files right, the most assistants at work at one moment, the most slots busy, time. Wrong if: the most
          at work is below min(parallel, assistants), a file is wrong more often than at parallel 1 (the regression
          arm), or a request dies in line.

What it cannot say: whether 8 finish sooner than 4 on your server. Above its slots they only wait; read the times.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]   # (this folder's calendar.py is not the stdlib's)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

import _out  # noqa: E402
from jevh import blueprint, context  # noqa: E402
from jevh.config import load_config  # noqa: E402
from jevh.llm import OpenAICompat  # noqa: E402
from jevh.orchestrator import Harness  # noqa: E402

RAW = HERE / "blueprint_parallel_raw.json"
SUMMARY = HERE / "blueprint_parallel_summary.txt"
ARMS = (1, 2, 4, 8)


def _get(url: str):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def busy(root: str) -> int:
    try:
        return sum(bool(s.get("is_processing")) for s in _get(root + "/slots"))
    except (OSError, ValueError, AttributeError):
        return 0


def wait_idle(root: str, seconds: float = 60) -> bool:
    end = time.time() + seconds
    while busy(root):
        if time.time() > end:
            return False
        time.sleep(1)
    return True


# ---------------------------------------------------------------- waiting in line

def queue_case(url: str, model: str, slots: int, arm: str, hold: int) -> dict:
    root, stop, rows, lock = context.server_root(url), threading.Event(), [], threading.Lock()
    context.DETECT["on"] = arm == "new"       # (off: the client does not ask about slots, which is how it was)
    t0 = time.time()

    def ask(i: int, waiting: bool) -> None:
        t = time.time()
        text = (f"Number {i}: say hello in five words." if waiting else
                f"Number {i}: write a very long story about a lighthouse keeper, at least 9000 words, no headings.")
        try:
            r = OpenAICompat(url, model, max_tokens=60 if waiting else hold).chat([{"role": "user", "content": text}], cancel=stop)
            row = {"ok": True, "tokens": r.output_tokens}
        except Exception as e:  # noqa: BLE001 - the failure is what is measured
            row = {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}
        with lock:
            rows.append({"waiting": waiting, "seconds": round(time.time() - t, 1), **row})
            if sum(r["waiting"] for r in rows) == slots:
                stop.set()                     # (the line is through: the long replies have done their part)
    try:
        ts = [threading.Thread(target=ask, args=(i, False)) for i in range(slots)]
        for t in ts:
            t.start()
        end = time.time() + 20
        while busy(root) < slots and time.time() < end:
            time.sleep(0.2)
        full = busy(root) >= slots
        more = [threading.Thread(target=ask, args=(slots + i, True)) for i in range(slots)]
        for t in more:
            t.start()
        for t in ts + more:
            t.join()
    finally:
        context.DETECT["on"] = True
    line = [r for r in rows if r["waiting"]]
    return {"stage": "queue", "arm": arm, "full": full, "waiting": len(line), "answered": sum(r["ok"] for r in line),
            "longest": max(r["seconds"] for r in line), "errors": sorted({r["error"] for r in line if not r["ok"]}),
            "seconds": round(time.time() - t0, 1), "pass": full and all(r["ok"] for r in line)}


# ---------------------------------------------------------------- real teams

def _agent(nid, title, desc):
    return {"id": nid, "kind": "agent", "title": title, "desc": desc, "persona": "daily_assistant", "x": 0, "y": 0}


def _table(k: int) -> dict:
    return _agent(f"t{k}", f"Table {k}", f"Make one file in the team folder, table_{k}.txt: the first 12 multiples of {k} "
                  f"({k} times 1 up to {k} times 12), one plain number per line and nothing else.")


CASES = [
    {"name": "eight_tables", "split": "main", "request": "Make the multiplication table files, one file per assistant.",
     "nodes": [_table(k) for k in (3, 4, 6, 7, 8, 9, 11, 13)], "edges": [],
     "files": {f"table_{k}.txt": [k * i for i in range(1, 13)] for k in (3, 4, 6, 7, 8, 9, 11, 13)}},
    {"name": "six_powers_joined", "split": "held", "request": "Make the powers files, then the totals file.",
     "nodes": [_agent(f"p{k}", f"Powers {k}", f"Make one file in the team folder, powers_{k}.txt: {k} to the power 1 up to "
                      f"{k} to the power 6, one plain number per line and nothing else.") for k in (2, 3, 4, 5, 6, 7)]
     + [_agent("sum", "Totals", "Add up the numbers inside each powers_N.txt file in the team folder, and make totals.txt "
               "there: the six totals in the order powers_2 to powers_7, one plain number per line and nothing else.")],
     "edges": [{"from": f"p{k}", "to": "sum"} for k in (2, 3, 4, 5, 6, 7)],
     "files": {**{f"powers_{k}.txt": [k ** i for i in range(1, 7)] for k in (2, 3, 4, 5, 6, 7)},
               "totals.txt": [sum(k ** i for i in range(1, 7)) for k in (2, 3, 4, 5, 6, 7)]}},
]


def set_up(cfg, url: str) -> None:
    """A throwaway workspace, and the server as it is, as the provider `bench`."""
    cfg.workspace = Path(tempfile.mkdtemp(prefix="jevh-team-bench-")) / "ws"
    # (a provider of its own with no engine: this bench can never start or swap a server; and no fallback to another model)
    cfg.providers["bench"] = {"type": "openai", "base_url": url, "native_tools": True}
    cfg.models = {}
    cfg.mcp_servers = {}
    cfg.jev = {**(cfg.jev or {}), "mode": "none"}
    cfg.raw = {**cfg.raw, "jev": cfg.jev, "learning": False}


def team_case(cfg, case: dict, width: int, root: str, timeout: float) -> dict:
    bps = blueprint.Blueprints(cfg.workspace / "blueprint.db")
    bp = bps.save(f"{case['name']} {width}", case["nodes"], case["edges"], options={"parallel": width, "check": False})
    at, peak, slots, lock, done = set(), [0], [0], threading.Lock(), threading.Event()
    stalls: list[str] = []

    def on_step(s: dict) -> None:
        with lock:
            (at.add if s["status"] == "running" else at.discard)(s["id"])
            peak[0] = max(peak[0], len(at))

    def on_activity(a: dict) -> None:
        if a.get("error") and "no tokens for" in a["text"]:
            stalls.append(a["text"][:160])

    def watch() -> None:
        while not done.wait(0.3):
            slots[0] = max(slots[0], busy(root))
    threading.Thread(target=watch, daemon=True).start()
    t0 = time.time()
    try:
        out = blueprint.run_blueprint(bp, case["request"], bps.get, lambda oe: Harness(cfg, on_event=oe), threading.Event(),
                                      timeout, on_step=on_step, cfg={**bps.cfg, "timeout_minutes": timeout / 60}, on_activity=on_activity)
    finally:
        done.set()
        bps.close()
    team = cfg.workspace / "sessions" / out["session"] / "team"
    right, wrong = 0, []
    for name, want in case["files"].items():
        try:
            got = [int(x) for x in re.findall(r"-?\d+", (team / name).read_text(encoding="utf-8", errors="replace"))]
        except OSError:
            got = None
        right += got == want
        if got != want:
            wrong.append(f"{name}: {'missing' if got is None else str(got)[:80]}")
    first = sum(not any(e["to"] == n["id"] for e in case["edges"]) for n in case["nodes"])
    problems = wrong + ([f"at most {peak[0]} at work, wanted {min(width, first)}"] if peak[0] != min(width, first) else []) \
        + ([f"{len(stalls)} requests died in line"] if stalls else []) + ([out["error"]] if out["status"] != "ok" else [])
    return {"stage": "team", "case": case["name"], "split": case["split"], "arm": width, "status": out["status"], "right": right,
            "files": len(case["files"]), "peak": peak[0], "slots": slots[0], "stalls": len(stalls),
            "sessions": len(set(out.get("sessions") or [])), "seconds": round(time.time() - t0, 1), "problems": problems, "pass": not problems}


def summarize(saved: dict) -> str:
    rows, med = saved["rows"], lambda xs: statistics.median(xs) if xs else 0
    out = [f"{saved['model']}, {saved['slots']} slots, {saved['repeat']} repeats{', held-out team' if saved['holdout'] else ''}"]
    for arm in ("old", "new"):
        rs = [r for r in rows if r["stage"] == "queue" and r["arm"] == arm]
        if rs:
            out.append(f"  queue {arm}: {sum(r['answered'] for r in rs)}/{sum(r['waiting'] for r in rs)} waiting requests answered, "
                       f"longest wait {max(r['longest'] for r in rs):.0f} s" + (f"; {rs[0]['errors'][0]}" if rs[0]["errors"] else ""))
    for arm in ARMS:
        rs = [r for r in rows if r["stage"] == "team" and r["arm"] == arm]
        if rs:
            out.append(f"  team parallel {arm}: {sum(r['pass'] for r in rs)}/{len(rs)} right, files {sum(r['right'] for r in rs)}/"
                       f"{sum(r['files'] for r in rs)}, at work at once {min(r['peak'] for r in rs)}, slots busy {max(r['slots'] for r in rs)}, "
                       f"died in line {sum(r['stalls'] for r in rs)}, median {med([r['seconds'] for r in rs]):.0f} s")
    bad = [r for r in rows if not r["pass"] and r["arm"] != "old"]
    out += ["failing:"] + [f"  {r['stage']} {r.get('case', '')} {r['arm']}: {'; '.join(r.get('problems') or r.get('errors'))}" for r in bad] if bad else ["nothing failing"]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", help="the model server (default: the config's strong model's)")
    ap.add_argument("--model", help="the model's name (default: what the server says it is)")
    ap.add_argument("--stage", choices=["all", "queue", "team"], default="all")
    ap.add_argument("--arms", default="1,2,4,8", help="the team stage's parallel settings")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--holdout", action="store_true", help="the held-out team instead of the main one")
    ap.add_argument("--hold", type=int, default=4500, help="tokens each long reply may take in the queue stage (over 30 s of work)")
    ap.add_argument("--timeout", type=float, default=900, help="seconds a team may take")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    out = _out.Out.of(a)
    raw, summary = (p.with_name(p.name.replace("parallel_", "parallel_holdout_")) if a.holdout else p for p in (RAW, SUMMARY))
    if a.offline:
        print(summarize(json.loads(out.read(raw).read_text(encoding="utf-8"))))
        return 0
    cfg = load_config()
    url = a.url or ((cfg.providers or {}).get(((cfg.models or {}).get("strong") or {}).get("provider") or "") or {}).get("base_url")
    if not url:
        print("say which model server: --url http://127.0.0.1:PORT/v1")
        return 2
    props = context.server_props(url, fresh=True) or {}
    root, slots, model = context.server_root(url), props.get("slots") or 0, a.model or props.get("model")
    if not model or (a.stage != "team" and not slots):
        print(f"{url} does not say its model and slots (is it up?): pass --model, and use --stage team")
        return 2
    if not wait_idle(root, 5):
        print(f"{url} is busy with something else: not starting")
        return 2
    print(f"{model} at {url}, {slots} slots", flush=True)
    set_up(cfg, url)
    global Harness
    real = Harness
    Harness = lambda c, on_event=None: real(c, on_event=on_event, model_override=f"bench:{model}")  # noqa: E731
    rows: list[dict] = []
    try:
        for i in range(a.repeat):              # (arms interleaved: drift hits all alike)
            for arm in ("old", "new") if a.stage in ("all", "queue") and not a.holdout else ():
                wait_idle(root)
                rows.append(queue_case(url, model, slots, arm, a.hold))
                print(f"queue {arm} #{i + 1}: {rows[-1]['answered']}/{rows[-1]['waiting']} answered, longest {rows[-1]['longest']} s", flush=True)
            for case in [c for c in CASES if (c["split"] == "held") == a.holdout] if a.stage in ("all", "team") else ():
                for width in [int(x) for x in a.arms.split(",")]:
                    wait_idle(root)
                    r = team_case(cfg, case, width, root, a.timeout)
                    rows.append(r)
                    print(f"team {case['name']} x{width} #{i + 1}: {'pass' if r['pass'] else 'FAIL ' + '; '.join(r['problems'])} "
                          f"({r['seconds']} s, {r['peak']} at once, {r['slots']} slots)", flush=True)
    finally:
        Harness = real
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    saved = {"model": model, "slots": slots, "repeat": a.repeat, "holdout": a.holdout, "rows": rows}
    text = summarize(saved)
    print("\n" + text)
    out.write(raw).write_text(json.dumps(saved, indent=1), encoding="utf-8")
    out.write(summary).write_text(text + "\n", encoding="utf-8")
    print(f"\nraw results: {out.where(out.write(raw))}")
    return 0 if all(r["pass"] for r in rows if r["arm"] != "old") else 1


if __name__ == "__main__":
    raise SystemExit(main())
