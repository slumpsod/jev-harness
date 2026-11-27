"""No Jev and the REPL tools: how well do the browser and desktop tools pick when the task's own model answers their
questions instead of a System One model?

With `jev.mode: none` the tools' questions (which control to click, is the goal done, is this button hard to undo) go to
the task's model through the REPL's jev() call (jevh/tools/_pick.py HostJev, jevh/light.py ask): one short side call per
question, one picked answer with one confidence, up to 40 options per question. With Jev they go to the System One
adapter. This runs the tools' own decision evals both ways, on the same cases:

  desktop   evals/desktop_cases.py: saved real windows (JevLab, Calculator, File Explorer), pick / done / gate
  browser   evals/browser_cases.py: whole do() goals in headless Chromium on the local test shop (evals/browser_site)

    python evals/bench/no_jev_tools.py                          # both stages, arms worker and laya, 3 repeats (desktop)
    python evals/bench/no_jev_tools.py --stage desktop --repeat 5
    python evals/bench/no_jev_tools.py --arms worker            # one arm
    python evals/bench/no_jev_tools.py --holdout                # the held-out cases of both evals
    python evals/bench/no_jev_tools.py --offline                # re-sweep the saved raw results

Arms:
  worker   the task's model (config models.strong: on Jed's machine Strata's Qwen3.8 Flash Next), through the same
           HostJev -> light.ask path the harness uses in a worker's REPL (JEVH_TOOLS_JEV=worker)
  laya     the adapter at config jev.url with model laya (light Jev, on the CPU)
  semif    the adapter with model semif (the full System One; needs the semif bridge up)

Needs: the strong model's server, the adapter for laya/semif, Playwright + Chromium for the browser stage. Nothing is
clicked on the real desktop (the desktop stage reads saved windows only). It does not measure what a side call costs
the worker's own prompt cache on a one-slot server (Strata): that shows only in full turns (evals/bench/desktop_tasks.py,
evals/bench/browser_tasks.py with the harness in jev.mode none).
Results: no_jev_tools_raw.json (+ _holdout) and no_jev_tools_summary.txt, through evals/_out.py.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALS = HERE.parent
ROOT = EVALS.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(EVALS))

import _out  # noqa: E402  (evals/_out.py: where a run's results go)

RAW = HERE / "no_jev_tools_raw.json"
RAW_HOLDOUT = HERE / "no_jev_tools_holdout_raw.json"
SUMMARY = HERE / "no_jev_tools_summary.txt"
ARMS = ("worker", "laya", "semif")

# ------------------------------------------------------------------ the worker arm's side of the REPL's jev() call
COST = {"calls": 0, "seconds": 0.0, "input_tokens": 0, "output_tokens": 0, "errors": 0}


def _worker_call():
    """What the harness does for a REPL's jev(state, questions) in jev.mode none (orchestrator handlers["jev"] ->
    Jev._ask("worker_jev") -> light.ask on the task's model), without a running turn."""
    from jevh import light
    from jevh.config import load_config
    from jevh.llm import make_llm, thinking_level, with_thinking
    cfg = load_config()
    s = light.settings(cfg.raw.get("jev"))
    block = with_thinking(dict(cfg.models["strong"]), thinking_level(cfg.raw), cfg.providers)
    llm = make_llm(block, cfg.providers)
    print(f"worker arm: {block.get('provider')}:{block.get('model')} (thinking off for the side call, as light.ask does)",
          flush=True)

    def call(name, *args):
        if name != "jev":
            raise RuntimeError(f"only jev() is wired in this bench, not {name}()")
        state, questions = args
        t = time.perf_counter()
        try:
            r = light.ask(llm, state, questions, s)
        except Exception:
            COST["errors"] += 1
            raise
        finally:
            COST["calls"] += 1
            COST["seconds"] += time.perf_counter() - t
        return r.as_dict()
    return call


def child(arm: str, stage: str, holdout: bool, repeat: int, key: str, folder: Path) -> None:
    """One arm, one stage, in its own process (the tools read their Jev from the environment once)."""
    from jevh.config import load_config
    cfg = load_config()
    if arm == "worker":
        os.environ["JEVH_TOOLS_JEV"] = "worker"
        sys.modules["__main__"]._call = _worker_call()   # (HostJev finds the harness's call on __main__)
    else:
        os.environ["JEVH_TOOLS_JEV"] = "local"
        os.environ["JEVH_JEV_URL"] = str(cfg.raw.get("jev", {}).get("url") or "http://127.0.0.1:33001")
        os.environ["JEVH_JEV_BACKEND"] = arm
    folder.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    if stage == "desktop":
        import desktop_cases as DC
        cases = DC.HOLDOUT if holdout else DC.TUNE
        rows = DC.run_live(cases, folder / "desktop_raw.json", repeat, key)
        DC.report(rows)
    else:
        sys.argv = ["browser_cases.py", "--out", str(folder)] + (["--holdout"] if holdout else []) + (["-k", key] if key else [])
        import browser_cases as BC
        BC.main()
    from jevh.tools._pick import TOTALS
    cost = {"seconds_total": round(time.time() - t0, 1), "tool_jev_calls": TOTALS["calls"],
            "tool_jev_seconds": round(TOTALS["seconds"], 1)}
    if arm == "worker":
        cost.update({f"model_{k}": (round(v, 1) if isinstance(v, float) else v) for k, v in COST.items()})
    (folder / "cost.json").write_text(json.dumps(cost, indent=1), encoding="utf-8")
    print("cost", json.dumps(cost), flush=True)


# ------------------------------------------------------------------ scoring
def score_desktop(rows: list[dict]) -> tuple[dict[str, list[int]], dict[str, list[bool]]]:
    """(tally kind -> [right, runs], per case -> [right per run]) for the tool's own layout."""
    import desktop_cases as DC
    tally: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    per: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        c = row["case"]
        name = f"{c['k']} {c['snap']} / {c['goal']}" + (f" [{c['element']}]" if c.get("element") else "") + (
            " (after: " + "; ".join(c["history"]) + ")" if c.get("history") else "")
        for run in row["runs"]:
            if "error" in run:
                ok = False
                tally["errors"][0] += 1
            elif c["k"] == "pick":
                ok = bool(DC.grade_pick(c, run, "jev"))
            elif c["k"] == "done":
                ok = run["done"] >= DC.DONE_YES if c["done"] else run["done"] < DC.DONE_NO
            else:
                ok = run["irreversible"] == c["irreversible"] and run["wanted"] == c["wanted"]
            kind = c["k"]
            tally[kind][0] += ok
            tally[kind][1] += 1
            per[name].append(ok)
    return dict(tally), dict(per)


def summarise(raw: dict, holdout: bool) -> str:
    lines = [f"No Jev and the REPL tools ({'held-out' if holdout else 'tuning'} cases): task's model vs System One",
             ""]
    arms = [a for a in ARMS if a in raw]
    for stage in ("desktop", "browser"):
        got = {a: raw[a][stage] for a in arms if stage in raw[a]}
        if not got:
            continue
        lines.append(f"== {stage}")
        if stage == "desktop":
            scored = {a: score_desktop(v["rows"]) for a, v in got.items()}
            kinds = sorted({k for t, _ in scored.values() for k in t})
            lines.append("  " + "kind".ljust(8) + "".join(a.rjust(16) for a in got))
            for k in kinds:
                lines.append("  " + k.ljust(8) + "".join(
                    (f"{scored[a][0].get(k, [0, 0])[0]}/{scored[a][0].get(k, [0, 0])[1]}").rjust(16) for a in got))
            cases = sorted({c for _, p in scored.values() for c in p})
            differ = [c for c in cases if len({sum(scored[a][1].get(c, [])) for a in got}) > 1
                      or any(not all(scored[a][1].get(c, [True])) for a in got)]
            if differ:
                lines.append("  cases not right every run (right runs per arm):")
                for c in differ:
                    lines.append("    " + "  ".join(f"{a} {sum(scored[a][1].get(c, []))}/{len(scored[a][1].get(c, []))}"
                                                    for a in got) + f"   {c}")
        else:
            lines.append("  " + "arm".ljust(8) + "right".rjust(8) + "false done".rjust(12) + "s/goal".rjust(8)
                         + "picks/goal".rjust(12))
            for a, v in got.items():
                rows = v["rows"]
                n = max(len(rows), 1)
                lines.append("  " + a.ljust(8) + f"{sum(r['ok'] for r in rows)}/{len(rows)}".rjust(8)
                             + str(sum(r["status"] == "done" and not r["check"] for r in rows)).rjust(12)
                             + f"{sum(r['secs'] for r in rows) / n:.1f}".rjust(8)
                             + f"{sum(r['calls'] for r in rows) / n:.1f}".rjust(12))
            names = [r["case"] for r in next(iter(got.values()))["rows"]]
            lines.append("  per goal (status, check):")
            for nm in names:
                cells = []
                for a, v in got.items():
                    r = next((x for x in v["rows"] if x["case"] == nm), None)
                    cells.append(f"{a} {'ok ' if r and r['ok'] else 'BAD'} {(r or {}).get('status', '-')[:14]:14}")
                lines.append(f"    {nm:18} " + "  ".join(cells))
        for a, v in got.items():
            lines.append(f"  cost {a}: {json.dumps(v.get('cost', {}))}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--stage", choices=("desktop", "browser", "all"), default="all")
    ap.add_argument("--arms", default="worker,laya", help="comma list of worker, laya, semif")
    ap.add_argument("--repeat", type=int, default=3, help="desktop: runs per case (browser goals run once per arm)")
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("-k", default="")
    ap.add_argument("--child", nargs=2, metavar=("ARM", "STAGE"), help=argparse.SUPPRESS)
    ap.add_argument("--child-dir", help=argparse.SUPPRESS)
    _out.add_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.child:
        return child(a.child[0], a.child[1], a.holdout, a.repeat, a.k, Path(a.child_dir))
    dest = _out.Out.of(a)
    raw_path = RAW_HOLDOUT if a.holdout else RAW
    if a.offline:
        raw = json.loads(dest.read(raw_path).read_text(encoding="utf-8"))
    else:
        prev = dest.write(raw_path)   # (a run of one stage or arm keeps what earlier runs saved for the others)
        raw = json.loads(prev.read_text(encoding="utf-8")) if prev.exists() else {}
        stages =("desktop", "browser") if a.stage == "all" else (a.stage,)
        base = dest.dir / "no_jev_tools" / ("holdout" if a.holdout else "tune")
        for arm in [x.strip() for x in a.arms.split(",") if x.strip()]:
            for stage in stages:
                folder = base / arm / stage
                print(f"\n=== {arm} / {stage}", flush=True)
                cmd = [sys.executable, str(Path(__file__).resolve()), "--child", arm, stage, "--child-dir", str(folder),
                       "--repeat", str(a.repeat)] + (["--holdout"] if a.holdout else []) + (["-k", a.k] if a.k else [])
                log = folder.parent / f"{stage}.log"
                folder.mkdir(parents=True, exist_ok=True)
                with open(log, "w", encoding="utf-8") as f:
                    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         encoding="utf-8", errors="replace")
                    for line in p.stdout:
                        f.write(line)
                        print("  " + line, end="", flush=True)
                    p.wait()
                entry: dict = {"exit": p.returncode}
                cost = folder / "cost.json"
                entry["cost"] = json.loads(cost.read_text(encoding="utf-8")) if cost.exists() else {}
                rows = folder / ("desktop_raw.json" if stage == "desktop" else "browser_local_results.json")
                if not rows.exists():
                    found = list(folder.rglob("browser_local_results.json")) if stage == "browser" else []
                    rows = found[0] if found else rows
                entry["rows"] = json.loads(rows.read_text(encoding="utf-8")) if rows.exists() else []
                raw.setdefault(arm, {})[stage] = entry
        out = dest.write(raw_path)
        out.write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"\nraw results saved to {dest.where(out)}")
    text = summarise(raw, a.holdout)
    print("\n" + text)
    if not a.offline:
        s = dest.write(SUMMARY if not a.holdout else HERE / "no_jev_tools_holdout_summary.txt")
        s.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
