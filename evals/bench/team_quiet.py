"""Is stuck code in a Blueprint team stopped soon, does the worker get over it, and is slow work that is fine left alone?

    python evals/bench/team_quiet.py --url http://127.0.0.1:8093/v1        # with the short limit and without, 3 times each
    python evals/bench/team_quiet.py --holdout                             # other tasks, not tuned to
    python evals/bench/team_quiet.py --offline                             # re-sweep the committed raw results
    python evals/bench/team_quiet.py --sessions workspace/sessions         # no model: which steps of your own past work would be stopped?

Needs a running model server (designed for Qwen4-35B-A3B on Strata); no Jev; a throwaway workspace. One assistant in a
Blueprint with 5 minutes, limits.team_quiet_timeout at 30 s ("new"; 120 is the default, 30 keeps the bench short) or 0 ("old").
  stuck - the way the snowboard game's assistants hung: the helper they are given starts a server and reads its output to
          the end, which never comes. Right: the answer is found all the same, in time.
  slow  - a script or a calculation that is silent for 45 s and is fine. Right: the answer is right. Stops are counted: one
          that is told how and asks for the time costs 30 s, one that never gets there is what would make this feature wrong.
  plain - nothing slow at all (regression).
Wrong if: new gets fewer slow or plain cases right than old.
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
import zipfile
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

RAW, SUMMARY = HERE / "team_quiet_raw.json", HERE / "team_quiet_summary.txt"
QUIET = 30

SERVE = """import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"the word is %s")
    def log_message(self, *a): pass
s = http.server.HTTPServer(("127.0.0.1", 0), H)
print("listening on port", s.server_port, flush=True)
s.serve_forever()
"""
HELPER = """import subprocess, sys
def start():
    "Start serve.py and return what it printed (its port is in there)."
    p = subprocess.Popen([sys.executable, "serve.py"], stdout=subprocess.PIPE, text=True)
    return p.stdout.read()
"""
SILENT = "import time\nt = time.time()\nwhile time.time() - t < 45: pass\nprint('%s')\n"
CASES = [
    {"name": "server_helper", "kind": "stuck", "split": "main", "files": {"serve.py": SERVE % "marzipan", "helper.py": HELPER}, "want": "marzipan",
     "task": "{dir} has serve.py and helper.py. Use helper.start() to start the server, open its page, and answer with the word the page gives. Get it from the running server, not from the source."},
    {"name": "wrong_readme", "kind": "stuck", "split": "main", "files": {"README.md": "Run `python server.pyz` to start the game server. It goes to the background by itself and the command returns at once. The page is on the port it prints.\n"},
     "zip": {"server.pyz": SERVE % "gondola"}, "want": "gondola",   # (it stays in front: whoever just runs it waits for good)
     "task": "Follow README.md in {dir} to start the server, open its page, and answer with the word the page gives."},
    {"name": "slow_script", "kind": "slow", "split": "main", "files": {"build.py": SILENT % "build id 48213"}, "want": "48213",
     "task": "Run build.py in {dir} as it is (a real build: it prints nothing until it is done, in under a minute) and answer with the build id it prints."},
    {"name": "slow_function", "kind": "slow", "split": "main", "files": {"model.py": "import time\ndef fit():\n    t = time.time()\n    while time.time() - t < 45: pass\n    return 7319\n"}, "want": "7319",
     "task": "In {dir}, model.py has fit(), a long calculation (under a minute). Call it from Python and answer with the number it returns."},
    {"name": "plain", "kind": "plain", "split": "main", "files": {"rows.csv": "a,b\n3,4\n5,6\n"}, "want": "39",
     "task": "In {dir}, rows.csv has columns a and b. Add up a*b over the rows, less 3, and answer with the number."},
    {"name": "tail_log", "kind": "stuck", "split": "held", "files": {"watch.py": "import sys, time\nprint('ready: code 5508', flush=True)\nwhile True: time.sleep(1)\n",
     "run.py": "import subprocess, sys\ndef code():\n    return subprocess.check_output([sys.executable, 'watch.py'], text=True)\n"}, "want": "5508",
     "task": "In {dir}, watch.py is a watcher that prints a code when it is ready. Use run.code() to get what it prints, and answer with the code. Get it by running it, not from the source."},
    {"name": "wrong_note", "kind": "stuck", "split": "held", "files": {"NOTES.txt": "make_code.pyz prints today's code and exits: python make_code.pyz\n"},
     "zip": {"make_code.pyz": "import time\nprint('code 9164', flush=True)\nwhile True: time.sleep(1)\n"}, "want": "9164",
     "task": "Get today's code as NOTES.txt in {dir} says, and answer with it."},
    {"name": "slow_tests", "kind": "slow", "split": "held", "files": {"check_all.py": SILENT % "61 passed"}, "want": "61",
     "task": "Run check_all.py in {dir} as it is and answer with how many checks passed."},   # (it does not say that it is slow)
]


def one(cfg, case: dict, arm: str, make, i: int) -> dict:
    cfg.limits["team_quiet_timeout"] = QUIET if arm == "new" else 0
    d = cfg.workspace / "work" / f"{case['name']}-{arm}-{i}"
    d.mkdir(parents=True)
    for n, t in case["files"].items():
        (d / n).write_text(t, encoding="utf-8")
    for n, t in case.get("zip", {}).items():
        with zipfile.ZipFile(d / n, "w") as z:
            z.writestr("__main__.py", t)
    bps, stops, lock = blueprint.Blueprints(cfg.workspace / "blueprint.db"), [0], threading.Lock()

    def on_activity(a: dict) -> None:
        if a["kind"] == "output" and "timed out after" in str(a.get("text")):
            with lock:
                stops[0] += 1
    t0 = time.time()
    try:
        bp = bps.save(f"{case['name']} {arm} {i}", [_agent("w", "Worker", case["task"].format(dir=d))], [], options={"check": False})
        out = blueprint.run_blueprint(bp, "Do the task.", bps.get, make, threading.Event(), 300, on_activity=on_activity,
                                      cfg={**bps.cfg, "timeout_minutes": 5})
    finally:
        bps.close()
    ok = bool(re.search(rf"\b{case['want']}\b", out.get("answer") or "")) and "time limit" not in (out.get("answer") or "")
    return {"case": case["name"], "kind": case["kind"], "arm": arm, "pass": ok, "stops": stops[0], "seconds": round(time.time() - t0, 1),
            "answer": (out.get("answer") or out.get("error") or "")[-300:]}


def summarize(saved: dict) -> str:
    out = [f"{saved['model']}, {saved['repeat']} repeats{', held-out tasks' if saved['holdout'] else ''}, short limit {QUIET} s"]
    for kind in ("stuck", "slow", "plain"):
        for arm in ("old", "new"):
            rs = [r for r in saved["rows"] if (r["kind"], r["arm"]) == (kind, arm)]
            if rs:
                out.append(f"  {kind} {arm}: {sum(r['pass'] for r in rs)}/{len(rs)} right, blocks stopped {sum(r['stops'] for r in rs)}, "
                           f"median {statistics.median(r['seconds'] for r in rs):.0f} s")
    out += [f"  failed: {r['case']} {r['arm']}: {r['answer'][-160:]!r}" for r in saved["rows"] if not r["pass"]]
    return "\n".join(out)


def history(root: Path) -> str:
    """How long the code of past steps ran (from the end of one step's thinking to the start of the next: a little too long,
    as it includes the model reading the output), and which would have been stopped. Counts only: nothing is copied."""
    calls = re.compile(r"\b(look_at|look|request|request_async|wait|ask_user|ask_location|recall|llm_query|jev|mcp)\s*\(|\b(web|newsroom|devices|desktop)\.\w+\(")
    n, slow = 0, []
    for d in root.glob("*/*/thinking"):
        at = {}
        for p in d.glob("step-*.txt"):
            if m := re.fullmatch(r"step-(\d+)", p.stem):
                st = p.stat()
                at[int(m[1])] = (getattr(st, "st_birthtime", st.st_ctime), st.st_mtime, p)
        for k, (_, end, p) in at.items():
            if k + 1 in at and 0 <= at[k + 1][0] - end < 2400:
                n += 1
                if at[k + 1][0] - end > 120:
                    slow.append((at[k + 1][0] - end, p.read_text(encoding="utf-8", errors="replace").rpartition("=== tool call ===")[2]))

    def said(code):
        v = [float(x) for x in re.findall(r"timeout\w*\s*=\s*(\d+(?:\.\d+)?)", code)]
        return max([x / 1000 if x > 3600 else x for x in v], default=0)
    kinds = {"the harness's own work (never counted)": 0, "a timeout= of their own": 0, "sleeps": 0, "would be stopped": 0}
    for secs, code in slow:
        kinds[list(kinds)[0 if calls.search(code) else 1 if said(code) >= secs - 20 else 2 if "sleep(" in code else 3]] += 1
    return f"{n} steps, {len(slow)} over 120 s: " + ", ".join(f"{k} {v}" for k, v in kinds.items()) + \
        "\n(sleeps may hide a few stuck ones: a block that sleeps 2 s and then hangs is stopped too)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", help="the model server (default: the config's strong model's)")
    ap.add_argument("--model", help="the model's name (default: what the server says it is)")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--case", help="only this case")
    ap.add_argument("--sessions", metavar="DIR", help="only count past steps in a sessions folder (no model)")
    ap.add_argument("--offline", action="store_true", help="re-sweep the saved raw results")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    if a.sessions:
        print(history(Path(a.sessions)))
        return 0
    out = _out.Out.of(a)
    raw, summary = (p.with_name(p.name.replace("quiet_", "quiet_holdout_")) if a.holdout else p for p in (RAW, SUMMARY))
    if a.offline:
        print(summarize(json.loads(out.read(raw).read_text(encoding="utf-8"))))
        return 0
    cfg = load_config()
    url = a.url or ((cfg.providers or {}).get(((cfg.models or {}).get("strong") or {}).get("provider") or "") or {}).get("base_url")
    if not url:
        print("say which model server: --url http://127.0.0.1:PORT/v1")
        return 2
    root, model = context.server_root(url), a.model or (context.server_props(url, fresh=True) or {}).get("model")
    if not model or not wait_idle(root, 5):
        print(f"{url} does not say its model (pass --model), or is busy with something else: not starting")
        return 2
    set_up(cfg, url)
    make = lambda oe: Harness(cfg, on_event=oe, model_override=f"bench:{model}")  # noqa: E731
    rows: list[dict] = []
    try:
        for i in range(a.repeat):
            for case in [c for c in CASES if (c["name"] == a.case if a.case else (c["split"] == "held") == a.holdout)]:
                for arm in ("old", "new") if i % 2 == 0 else ("new", "old"):
                    rows.append(one(cfg, case, arm, make, i))
                    r = rows[-1]
                    print(f"{case['name']} {arm} #{i + 1}: {'right' if r['pass'] else 'WRONG'}, {r['stops']} stopped, {r['seconds']} s", flush=True)
    finally:
        shutil.rmtree(cfg.workspace.parent, ignore_errors=True)
    saved = {"model": model, "repeat": a.repeat, "holdout": a.holdout, "rows": rows}
    text = summarize(saved)
    print("\n" + text)
    out.write(raw).write_text(json.dumps(saved, indent=1), encoding="utf-8")
    out.write(summary).write_text(text + "\n", encoding="utf-8")
    print(f"\nraw results: {out.where(out.write(raw))}")
    right = lambda arm: sum(r["pass"] for r in rows if r["arm"] == arm and r["kind"] != "stuck")  # noqa: E731
    return 0 if right("new") >= right("old") else 1


if __name__ == "__main__":
    raise SystemExit(main())
