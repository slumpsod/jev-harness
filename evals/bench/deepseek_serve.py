"""Live bench: DeepSeek V4.1 Flash 1017 (ISTA-DAS GSQ-RCO Coder, IQ2_XXS) as the harness's strong model, against the
model it replaces, on full harness turns. Every server is started and stopped through jevh/engine.py (the same code
the harness uses for a provider's `engine:` block), so the bench also exercises that path.

Servers (SERVERS below, --servers to pick):
  qwen_coder   the current strong model: Qwen3.8-Flash-Next Coder IQ1_M on Strata (the reference: what already works)
  ds_llamacpp  DeepSeek on llama.cpp (--llama-server; b12521+ has --moe-cache-mib, --lazy-mode and draft-dspark),
               experts placed by llama.cpp's fitter, both GPUs, Engram read from the SSD row by row
  ds_dspark    the same plus the DSpark drafter (speculative decoding, --drafter)
  ds_tandem    DeepSeek on tandem.cpp (--tandem-server; llama.cpp + an expert cache that keeps hot experts on the GPUs
               and splits misses between CPU and GPU; Windows build: llama-bin/deepseek/build-tandem-windows.ps1),
               --tandem-gpu-layers expert layers pinned on the GPUs, the rest in RAM behind the cache
  ds_strata    DeepSeek on Strata's own engine (strata-dsv41 0.1.59, the last one: Strata dropped DeepSeek in 0.2.14)

Tasks (the same ones evals/bench/serve_compare.py uses, so results line up with the Qwen 27B serving bench):
  - 6 coding tasks with hidden pytest suites (serve_tasks.py): score = share of hidden tests passed; these are also the
    regression set (the Qwen coder solves them today, so a DeepSeek loss there is a regression)
  - ARC-AGI-1 puzzles (arc.py): exact match. --holdout uses ARC ids never used while tuning the servers
Each (task, server, repeat) is one row; a stopped run resumes where it left off. Local models vary run to run: use
--reps 2+ (default 2) and read rates, not single passes. Cost per run: wall time, output and thinking tokens, steps.

    python evals/bench/deepseek_serve.py --dry                       # the plan and the server command lines
    python evals/bench/deepseek_serve.py --servers qwen_coder,ds_llamacpp --coding 6 --arc 4
    python evals/bench/deepseek_serve.py --holdout --arc 8 --coding 0
    python evals/bench/deepseek_serve.py --report                    # this machine's rows
    python evals/bench/deepseek_serve.py --offline                   # the committed rows

Needs: a running Jev (config.yaml jev.url), the GGUFs (--model-dir: the IQ2_XXS shards with the Engram file linked as
shard 6, the mmproj; --drafter: dspark-DeepSeek-V4.1-Flash-1017-Q8_0.gguf), llama-server b12521+ (--llama-server),
Strata 0.2.x for qwen_coder (`strata` on PATH, preset --qwen-preset), and for ds_strata the old Strata server and
engine (--strata-config: a run config JSON naming strata-dsv41.exe; --strata-server: Strata 0.1.57's serve/server.py).
Nothing else may hold the GPUs. Designed for an RTX 4080 16 GB + RTX 3090 24 GB, 64 GB RAM, PCIe 5 NVMe.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import _out  # noqa: E402
from serve_compare import arc_tasks, grade_coding, run_turn, seed_task  # noqa: E402

RUNS = HERE / "runs" / "deepseek_serve"
ROWS = RUNS / "rows.jsonl"
RAW = HERE / "deepseek_serve_raw.json"
SUMMARY = HERE / "deepseek_serve_summary.txt"
HELD_ARC = ["c48954c1", "e7639916", "15663ba9", "e66aafb8", "759f3fd3", "351d6448", "a3f84088", "9b365c51"]
DS_SHARD1 = "DeepSeek-V4.1-Flash-1017-GSQ-RCO-Coder-IQ2_XXS-00001-of-00006.gguf"
DS_MMPROJ = "mmproj-DeepSeek-V4.1-Flash-1017-BF16.gguf"


def _strata(args: list[str]) -> list[str]:
    """`strata ...` as a command line: on Windows the CLI is a PowerShell script (strata.ps1)."""
    exe = shutil.which("strata")
    if exe and exe.lower().endswith(".ps1"):
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe, *args]
    if os.name == "nt" and not exe:
        return ["powershell", "-NoProfile", "-Command", "strata " + " ".join(f'"{x}"' for x in args)]
    return [exe or "strata", *args]


def servers(a) -> dict[str, dict]:
    """name -> {label, base_url, model, engine (jevh/engine.py spec), extra (request body), context}."""
    md = Path(a.model_dir) if a.model_dir else None
    shard = str(next(md.rglob(DS_SHARD1), md / DS_SHARD1)) if md else DS_SHARD1
    mmproj = str(next(md.rglob(DS_MMPROJ), md / DS_MMPROJ)) if md else DS_MMPROJ
    ll = [a.llama_server, "-m", shard, "--mmproj", mmproj, "-fit", "on", "-fitt", a.fit_margin, "-b", str(a.ubatch),
          "-ub", str(a.ubatch), "-fa", "on", "-c", str(a.ctx), "--parallel", "1", "--jinja", "--metrics", "--slots",
          "--lazy-mode", "on", "--no-repack", "-t", str(a.threads), "--host", "127.0.0.1", "--port", "8085",
          "--alias", "deepseek-v4.1-flash-coder"]
    ds_extra = {"chat_template_kwargs": {"reasoning_effort": a.effort}, "temperature": 1.0, "top_p": 1.0}
    out = {
        "qwen_coder": {"label": "Qwen3.8 Flash-Next Coder IQ1_M, Strata", "base_url": "http://127.0.0.1:8083/v1",
                       "model": a.qwen_model, "context": 262144, "extra": {},
                       "engine": {"command": _strata(["launch", "--preset", a.qwen_preset, "--no-tui", "--yes"]),
                                  "stop_command": _strata(["launch", "--stop", "--preset", a.qwen_preset]),
                                  "launcher": True, "ready_timeout": 1200}},
        "ds_llamacpp": {"label": "DeepSeek V4.1 Coder IQ2_XXS, llama.cpp", "base_url": "http://127.0.0.1:8085/v1",
                        "model": "deepseek-v4.1-flash-coder", "context": a.ctx, "extra": ds_extra,
                        "engine": {"command": ll, "ready_timeout": 1200}},
        "ds_dspark": {"label": "DeepSeek ... llama.cpp + DSpark", "base_url": "http://127.0.0.1:8085/v1",
                      "model": "deepseek-v4.1-flash-coder", "context": a.ctx, "extra": ds_extra,
                      "engine": {"command": ll + ["-md", a.drafter or "dspark.gguf", "--spec-type", "draft-dspark",
                                                  "--spec-draft-n-max", "3", "-ngld", "99"], "ready_timeout": 1200}},
    }
    if a.tandem_server:
        n = a.tandem_gpu_layers                       # the last n layers' experts on the GPUs: 3 on the 4080, the rest on the 3090
        first = 40 - n
        cu0 = "|".join(str(i) for i in range(first, first + 3))
        cu1 = "|".join(str(i) for i in range(first + 3, 40))
        tl = [a.tandem_server, "-m", shard, "--mmproj", mmproj, "-ngl", "99",
              # ONE -ot, comma-separated: tandem.cpp (like current llama.cpp) keeps only the last -ot given
              "-ot", rf"blk\.({cu0})\.ffn_.*_exps=CUDA0,blk\.({cu1})\.ffn_.*_exps=CUDA1,exps=CPU",
              "--moe-cache-mib", "auto", "--moe-cache-margin-mib", "1500", "-np", "1", "-c", str(a.ctx), "-fa", "on",
              "--jinja", "--metrics", "--slots", "--lazy-mode", "on", "-t", str(a.threads), "--host", "127.0.0.1",
              "--port", "8085", "--alias", "deepseek-v4.1-flash-coder"]
        out["ds_tandem"] = {"label": "DeepSeek ... tandem.cpp", "base_url": "http://127.0.0.1:8085/v1",
                            "model": "deepseek-v4.1-flash-coder", "context": a.ctx, "extra": ds_extra,
                            "engine": {"command": tl, "env": {"LLAMA_MOE_UBATCH": str(a.ubatch)}, "ready_timeout": 1200}}
    if a.strata_config:
        out["ds_strata"] = {"label": "DeepSeek ... Strata dsv41 0.1.59", "base_url": "http://127.0.0.1:8086/v1",
                            "model": "deepseek-v4.1-flash", "context": a.ctx, "extra": {},
                            "engine": {"command": [sys.executable if not a.strata_python else a.strata_python,
                                                   a.strata_server, "--engine", "strata", "--config", a.strata_config,
                                                   "--port", "8086"], "ready_timeout": 1200,
                                       "cwd": str(Path(a.strata_server).parent.parent)}}
    return out


def start(name: str, spec: dict):
    from jevh.engine import Engine
    eng = Engine(f"bench-{name}", spec["base_url"], spec["engine"], state_dir=RUNS / "engines")
    t0 = time.time()
    eng.ensure(say=lambda m: print(f"  [{name}] {m}", flush=True))
    print(f"  [{name}] up after {time.time() - t0:.0f} s", flush=True)
    return eng


def run_item(item: dict, name: str, spec: dict, a) -> dict:
    block = {"provider": "serve_bench", "model": spec["model"], "think": "unlimited", "context_length": spec["context"]}
    if spec["extra"]:
        block["extra"] = spec["extra"]
    ws = RUNS / "ws" / f"{item['key']}__{name}__r{item['rep']}"
    if ws.exists():
        shutil.rmtree(ws, ignore_errors=True)
    row = {"task": item["key"], "kind": item["kind"], "server": name, "rep": item["rep"], "error": None,
           "when": time.strftime("%Y-%m-%d %H:%M")}
    try:
        if item["kind"] == "code":
            task = item["task"]
            seed_task(task, ws)
            r = run_turn(task["prompt"].replace("{dir}", str(ws)), ws, block, spec["base_url"], a.limit_code)
            g = grade_coding(task, ws)
            row.update(r, passed=g["passed"], total=g["total"], correct=g["all_passed"], tail=g["tail"])
        else:
            import arc
            tid, task = item["task"]
            ws.mkdir(parents=True, exist_ok=True)
            puzzle = ws / "puzzle.json"
            puzzle.write_text(json.dumps({"train": task["train"], "test": [{"input": t["input"]} for t in task["test"]]}),
                              encoding="utf-8")
            r = run_turn(arc.HARNESS_MSG.format(path=puzzle), ws, block, spec["base_url"], a.limit_arc)
            grid = arc.parse_grid(r["answer"])
            row.update(r, correct=grid == task["test"][0]["output"], grid=grid is not None)
    except Exception as e:  # noqa: BLE001 - a crash is a result
        row.update(error=f"{type(e).__name__}: {e}"[:400], correct=False, seconds=0, output=0, thinking=0, input=0,
                   steps=0, bounces=0, timed_out=False)
    return row


def load_rows() -> list[dict]:
    return [json.loads(x) for x in ROWS.read_text(encoding="utf-8").splitlines() if x.strip()] if ROWS.exists() else []


def report(rows: list[dict]) -> str:
    if not rows:
        return "no results yet"
    names = list(dict.fromkeys(r["server"] for r in rows))
    by = {n: [r for r in rows if r["server"] == n] for n in names}
    keys = sorted({(r["task"], r["rep"]) for r in rows})
    both = [k for k in keys if all(any((r["task"], r["rep"]) == k for r in by[n]) for n in names)]
    solved_all = {k for k in both if all(next(r for r in by[n] if (r["task"], r["rep"]) == k)["correct"] for n in names)}
    L = [f"deepseek_serve: {len(rows)} runs; {len(both)} (task, rep) pairs on every server; {len(solved_all)} solved by all\n"]
    head = f"{'server':14}{'solved':>10}{'code':>8}{'ARC':>8}{'tests%':>8}{'min/run':>9}{'min (all ok)':>14}" \
           f"{'out tok':>9}{'think':>8}{'steps':>7}{'t/o':>5}{'err':>5}"
    L += [head, "-" * len(head)]
    for n in names:
        rs = [r for r in by[n] if (r["task"], r["rep"]) in both] or by[n]
        code = [r for r in rs if r["kind"] == "code"]
        arcs = [r for r in rs if r["kind"] == "arc"]
        ok = [r for r in rs if (r["task"], r["rep"]) in solved_all]
        pct = statistics.mean(r["passed"] / r["total"] for r in code) * 100 if code else float("nan")
        L.append(f"{n:14}{sum(r['correct'] for r in rs):>5}/{len(rs):<4}{sum(r['correct'] for r in code):>4}/{len(code):<3}"
                 f"{sum(r['correct'] for r in arcs):>4}/{len(arcs):<3}{pct:>7.0f}%"
                 f"{statistics.mean(r['seconds'] for r in rs) / 60:>9.1f}"
                 f"{(statistics.mean(r['seconds'] for r in ok) / 60 if ok else float('nan')):>14.1f}"
                 f"{statistics.mean(r['output'] for r in rs):>9,.0f}{statistics.mean(r['thinking'] for r in rs):>8,.0f}"
                 f"{statistics.mean(r['steps'] for r in rs):>7.1f}{sum(r['timed_out'] for r in rs):>5}"
                 f"{sum(bool(r['error']) for r in rs):>5}")
    if "qwen_coder" in by:
        L += ["", "against the reference (qwen_coder), same (task, rep):"]
        for n in names:
            if n == "qwen_coder":
                continue
            gained = [k for k in both if _ok(by[n], k) and not _ok(by["qwen_coder"], k)]
            lost = [k for k in both if _ok(by["qwen_coder"], k) and not _ok(by[n], k)]
            L.append(f"  {n}: gained {len(gained)} {_names(gained)}; LOST (regressions) {len(lost)} {_names(lost)}")
    L += ["", "failing runs:"]
    for r in rows:
        if not r["correct"]:
            extra = f" {r.get('passed')}/{r.get('total')} tests" if r["kind"] == "code" else ""
            L.append(f"  {r['server']:12} {r['task']:10} r{r['rep']}{extra}{' TIMEOUT' if r['timed_out'] else ''}"
                     f"{' ERR ' + r['error'][:120] if r['error'] else ''}")
    L += ["", "min (all ok) = mean minutes on the runs every server solved, so giving up early is not rewarded."]
    return "\n".join(L)


def _ok(rs, k) -> bool:
    r = next((r for r in rs if (r["task"], r["rep"]) == k), None)
    return bool(r and r["correct"])


def _names(ks) -> str:
    return "(" + ", ".join(f"{t} r{p}" for t, p in ks) + ")" if ks else ""


def plan(a) -> list[dict]:
    from serve_tasks import TASKS
    import arc
    codes = list(TASKS.values())[: a.coding]
    if a.holdout:
        arcs = [t for t in arc.load_tasks(400, 0) if t[0] in HELD_ARC][: a.arc]
    else:
        arcs = arc_tasks(a.arc, False) if a.arc else []
    items = []
    for rep in range(1, a.reps + 1):
        items += [{"key": t["id"], "kind": "code", "task": t, "rep": rep} for t in codes]
        items += [{"key": tid, "kind": "arc", "task": (tid, t), "rep": rep} for tid, t in arcs]
    return [i for i in items if not a.only or i["key"] in a.only]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--servers", default="qwen_coder,ds_llamacpp")
    ap.add_argument("--llama-server", default=os.environ.get("LLAMA_SERVER") or shutil.which("llama-server") or "llama-server")
    ap.add_argument("--model-dir", default=os.environ.get("DEEPSEEK_DIR"), help="folder with the IQ2_XXS shards and the mmproj")
    ap.add_argument("--drafter", default=os.environ.get("DEEPSEEK_DRAFTER"), help="dspark-DeepSeek-V4.1-Flash-1017-Q8_0.gguf")
    ap.add_argument("--qwen-preset", default="Coder IQ1_M 256K both")
    ap.add_argument("--qwen-model", default="qwen3.8-flash-next-coder-iq1_m")
    ap.add_argument("--tandem-server", default=os.environ.get("TANDEM_SERVER"), help="ds_tandem: tandem.cpp's llama-server")
    ap.add_argument("--tandem-gpu-layers", type=int, default=11, help="ds_tandem: expert layers kept on the GPUs")
    ap.add_argument("--strata-config", help="ds_strata: a Strata run config naming strata-dsv41.exe")
    ap.add_argument("--strata-server", help="ds_strata: Strata 0.1.57's serve/server.py")
    ap.add_argument("--strata-python", help="ds_strata: the python that runs it (Strata's own)")
    ap.add_argument("--ctx", type=int, default=131072)
    ap.add_argument("--ubatch", type=int, default=2048)
    ap.add_argument("--threads", type=int, default=20)
    ap.add_argument("--fit-margin", default="1024,1024", help="MiB left free per GPU by llama.cpp's fitter")
    ap.add_argument("--effort", default=50, help="DeepSeek reasoning_effort (1-100 or low/medium/high/max)")
    ap.add_argument("--coding", type=int, default=6)
    ap.add_argument("--arc", type=int, default=4)
    ap.add_argument("--holdout", action="store_true", help="ARC: the held-out ids")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--limit-code", type=float, default=25 * 60)
    ap.add_argument("--limit-arc", type=float, default=30 * 60)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--offline", action="store_true")
    _out.add_args(ap)
    a = ap.parse_args()
    dest = _out.Out.of(a)
    if a.offline:
        print(report(json.loads(dest.read(RAW).read_text(encoding="utf-8"))))
        return
    if a.report:
        print(report(load_rows()))
        return
    srv = servers(a)
    names = [n for n in a.servers.split(",") if n]
    for n in names:
        if n not in srv:
            raise SystemExit(f"unknown server {n} (have: {', '.join(srv)})")
    items = plan(a)
    print(f"{len(items)} runs per server x {len(names)} servers")
    if a.dry:
        for n in names:
            print(f"{n}: {' '.join(map(str, srv[n]['engine']['command']))}")
        for i in items:
            print(f"  {i['kind']:5} {i['key']} r{i['rep']}")
        return
    RUNS.mkdir(parents=True, exist_ok=True)
    done = {(r["task"], r["server"], r["rep"]) for r in load_rows()}
    for n in names:
        todo = [i for i in items if (i["key"], n, i["rep"]) not in done]
        if not todo:
            continue
        eng = start(n, srv[n])
        try:
            for k, item in enumerate(todo):
                eng.ensure()   # (brought back if it died on the last task)
                row = run_item(item, n, srv[n], a)
                with open(ROWS, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                print(f"[{n} {k + 1}/{len(todo)}] {item['key']:10} r{item['rep']} {'RIGHT' if row['correct'] else 'wrong'} "
                      f"{row['seconds'] / 60:5.1f} min {row['output']:>7,} out {row['steps']:>2} steps"
                      f"{' TIMEOUT' if row['timed_out'] else ''}{' ERR ' + row['error'] if row['error'] else ''}", flush=True)
        finally:
            eng.stop()
    rows = load_rows()
    dest.write(RAW).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    dest.write(SUMMARY).write_text(report(rows), encoding="utf-8")
    print(f"raw: {dest.where(dest.write(RAW))}   summary: {dest.where(dest.write(SUMMARY))}\n\n{report(rows)}")


if __name__ == "__main__":
    main()
