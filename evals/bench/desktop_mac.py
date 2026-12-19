"""Desktop bench for macOS: the `desktop` tool on real Mac apps (TextEdit, Calculator) through the Accessibility backend
(jevh/tools/_macui.py), with live Jev and the live worker model. The Mac counterpart of desktop_tasks.py (Windows, JevLab).

Two stages:
  tool   the tool alone, as a worker calls it: desktop.open / do / read / key, with this machine's Jev (the light one when
         jev.mode is light). Measures the backend and Jev's picks on Mac windows, without a worker model in the way.
  turn   full harness turns (`jevh -c`): a plain request ("type ... into a new TextEdit document") goes through routing,
         the worker and the tool, as a user's would.
Every check reads the truth from outside the tool: TextEdit's document text through AppleScript, the Calculator display
from the AX tree (code, not Jev). The model's account of what it did counts for nothing.

Nothing of the user's is touched: it works only in NEW untitled TextEdit documents it makes (closed again without saving)
and in Calculator. WHILE IT RUNS IT DRIVES THE MOUSE AND KEYBOARD: don't use the Mac.
Needs: Accessibility permission for the Python that runs it (System Settings > Privacy & Security > Accessibility), the
models this checkout's config names, and the Jev adapter. A run started from an app (Terminal, an IDE, Claude) needs the
permission for THAT app; mac/run_as_agent.sh runs it as a LaunchAgent, so the Python's own permission applies.

    python evals/bench/desktop_mac.py                       # both stages, 3 repeats
    python evals/bench/desktop_mac.py --stage tool -k calc  # only the tool stage's tasks whose name has "calc"
    python evals/bench/desktop_mac.py --holdout             # only the held-out tasks
    python evals/bench/desktop_mac.py --offline             # the summary again from the saved results

Results: desktop_mac_raw.json and desktop_mac_summary.txt (a live run writes to workspace/evals/<backend>/bench/; see
evals/_out.py). Designed on: an M2 Max Mac Studio, macOS 26.4, light Jev (Laya v6 on the CPU), worker Qwen3.8-Flash-Next
Coder on Strata.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE]   # (calendar.py beside this one hides Python's own)
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(REPO))
import _out  # noqa: E402

RAW = HERE / "desktop_mac_raw.json"
SUMMARY = HERE / "desktop_mac_summary.txt"


# ------------------------------------------------------------------ ground truth, outside the tool
def osa(script: str) -> str:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=30)
    return r.stdout.strip()


def textedit_docs() -> list[str]:
    n = osa('tell application "TextEdit" to count documents') or "0"
    return [osa(f'tell application "TextEdit" to get text of document {i}') for i in range(1, int(n) + 1)]


def textedit_new() -> str:
    """A new untitled document, in front; returns its window title."""
    osa('tell application "TextEdit" to activate')
    osa('tell application "TextEdit" to make new document')
    time.sleep(0.8)
    return osa('tell application "TextEdit" to get name of front document')


def textedit_close_untitled() -> None:
    """Close every document the bench made (untitled, never saved), without saving."""
    osa('tell application "TextEdit" to close (every document whose path is missing value) saving no')


def calculator_display(ui) -> str:
    """The Calculator's display, from the AX tree (static text of the result area), by code."""
    wins = [w for w in ui.windows() if w["exe"] == "Calculator"]
    if not wins:
        return ""
    texts = [r for r in ui.snapshot(wins[0]["hwnd"]) if r["ct"] == 50020 and (r["value"] or r["name"])]
    vals = [(r["value"] or r["name"]).replace("‎", "").replace(",", "").strip() for r in texts]
    nums = [v for v in vals if re.fullmatch(r"-?[\d.]+", v)]
    return nums[-1] if nums else (vals[-1] if vals else "")


def calculator_reset() -> None:
    osa('tell application "Calculator" to activate')
    time.sleep(0.5)
    subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 53'], timeout=10)   # Esc = clear
    time.sleep(0.2)


# ------------------------------------------------------------------ tasks
def tool_tasks():
    """(name, held_out, setup, run(desktop) -> result, check(ui, result) -> (ok, detail))"""
    words = ["harbor", "copper", "meadow", "falcon", "saffron", "willow"]

    def type_text(D):
        w = random.choice(words)
        title = textedit_new()
        text = f"Bench wrote {w} {random.randint(100, 999)}"
        r = D.do("type the note into the document", window=title, values={"note": text})
        return {"r": r, "want": text}

    def type_check(ui, x):
        docs = textedit_docs()
        ok = any(x["want"] in d for d in docs)
        return ok, f"wanted {x['want']!r}; documents: {[d[:60] for d in docs]}"

    def calc(D, a, b, op_word, op):
        calculator_reset()
        r = D.do(f"compute {a} {op_word} {b}", window="Calculator")
        return {"r": r, "want": str(eval(f"{a}{op}{b}"))}  # noqa: S307 - two ints and an operator of ours

    def calc_check(ui, x):
        got = calculator_display(ui)
        return got == x["want"], f"wanted {x['want']}; display {got!r}"

    def read_doc(D):
        title = textedit_new()
        code = str(random.randint(10000, 99999))
        osa(f'tell application "TextEdit" to set text of front document to "Shopping: eggs, flour. Gate code {code}. Call Lisa."')
        time.sleep(0.5)
        ans = D.read("what is the gate code?", window=title)
        return {"r": ans, "want": code}

    def read_check(ui, x):
        return x["want"] in str(x["r"]), f"wanted {x['want']} in the read; got {str(x['r'])[:200]!r}"

    def menu_bold(D):
        title = textedit_new()
        osa('tell application "TextEdit" to set text of front document to "make me bold"')
        time.sleep(0.4)
        D.key("ctrl+a", window=title)   # (Cmd+A: the tool's own read-back uses the same combo)
        r = D.do("make the selected text bold using the Format menu", window=title)
        return {"r": r}

    def bold_check(ui, x):
        font = osa('tell application "TextEdit" to get font of character 1 of front document')
        return "bold" in font.lower(), f"font of the first character: {font!r}"

    def open_app(D):
        osa('tell application "Calculator" to quit')
        time.sleep(1.0)
        r = D.open("calculator")
        return {"r": r}

    def open_check(ui, x):
        return any(w["exe"] == "Calculator" for w in ui.windows()), f"open() said {x['r'].get('status')}"

    return [
        ("open-calculator", False, open_app, open_check),
        ("type-textedit", False, type_text, type_check),
        ("calc-multiply", False, lambda D: calc(D, 37, 19, "times", "*"), calc_check),
        ("calc-subtract", True, lambda D: calc(D, 905, 488, "minus", "-"), calc_check),
        ("read-textedit", False, read_doc, read_check),
        ("menu-bold", True, menu_bold, bold_check),
    ]


def turn_tasks():
    """(name, held_out, request, check(answer) -> (ok, detail)); checks read the apps, not the answer, where they can."""
    def typed(want):
        def check(ans, ui):
            docs = textedit_docs()
            return any(want in d for d in docs), f"documents: {[d[:60] for d in docs]}"
        return check

    def calc(want):
        def check(ans, ui):
            got = calculator_display(ui)
            return got == want and want in ans.replace(",", ""), f"display {got!r}; answer {ans[:120]!r}"
        return check

    n = random.randint(100, 999)
    return [
        ("turn-type", False, f"Open a new TextEdit document and type exactly: Bench test {n}", typed(f"Bench test {n}")),
        ("turn-calc", False, "Use the Calculator app to work out 46 times 23 and tell me the result.", calc("1058")),
        ("turn-calc-held", True, "In Calculator, compute 1234 minus 567. What does it show?", calc("667")),
    ]


# ------------------------------------------------------------------ running
def jev_for_tools() -> None:
    """The tools ask the Jev this checkout's config uses (the light one in light mode), as the harness sets it up."""
    from jevh.config import load_config
    cfg = load_config()
    light = cfg.jev.get("mode") == "light"
    os.environ.setdefault("JEVH_JEV_URL", cfg.jev.get("url", "http://127.0.0.1:33001"))
    os.environ.setdefault("JEVH_JEV_BACKEND", (cfg.jev.get("light") or {}).get("backend", "laya") if light
                          else cfg.jev.get("backend", "semif"))


def run_tool(reps: int, keep, holdout: bool) -> list[dict]:
    from jevh.tools import desktop as D
    from jevh.tools._macui import MacUI
    jev_for_tools()
    ui = MacUI()
    rows = []
    for name, held, run, check in tool_tasks():
        if holdout and not held or not keep(name):
            continue
        for i in range(reps):
            t = time.monotonic()
            s = D.session()
            calls = s.jev_calls
            try:
                x = run(D)
                time.sleep(0.6)
                ok, detail = check(ui, x)
                err = None
            except Exception as e:  # noqa: BLE001 - a crash is a failed run, with its reason
                ok, detail, err, x = False, "", f"{type(e).__name__}: {e}", {}
            r = x.get("r") if isinstance(x, dict) else None
            rows.append({"stage": "tool", "task": name, "held": held, "rep": i, "pass": ok, "detail": detail, "error": err,
                         "status": r.get("status") if isinstance(r, dict) else None,
                         "actions": r.get("actions") if isinstance(r, dict) else None,
                         "jev_calls": D.session().jev_calls - calls, "seconds": round(time.monotonic() - t, 1)})
            print(f"  tool {name:16} {'PASS' if ok else 'FAIL'}  {rows[-1]['seconds']:5.1f}s  {detail[:110]}"
                  + (f"  [{err}]" if err else ""), flush=True)
            textedit_close_untitled()
    return rows


def run_turns(reps: int, keep, holdout: bool, limit: float) -> list[dict]:
    from jevh.tools._macui import MacUI
    ui = MacUI()
    rows = []
    jevh = [sys.executable, "-m", "jevh.cli"]
    for name, held, request, check in turn_tasks():
        if holdout and not held or not keep(name):
            continue
        for i in range(reps):
            if "calc" in name.lower():
                calculator_reset()
            t = time.monotonic()
            try:
                p = subprocess.run(jevh + ["-c", request], capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=limit * 60, cwd=str(REPO))
                out = p.stdout
                box = re.findall(r"│(.*?)│", out)
                answer = " ".join(s.strip() for s in box)
                ok, detail = check(answer, ui)
                err = None if p.returncode == 0 else f"exit {p.returncode}: {p.stderr[-200:]}"
                used = bool(re.search(r"desktop\.", out))
                steps = len(re.findall(r"\[[a-z_]+ step \d+\]", out))
            except subprocess.TimeoutExpired:
                ok, detail, err, used, steps = False, "", f"over {limit} minutes", False, None
            rows.append({"stage": "turn", "task": name, "held": held, "rep": i, "pass": ok, "detail": detail,
                         "error": err, "used_desktop": used, "steps": steps, "seconds": round(time.monotonic() - t, 1)})
            print(f"  turn {name:16} {'PASS' if ok else 'FAIL'}  {rows[-1]['seconds']:5.1f}s  steps {steps}  {detail[:100]}"
                  + (f"  [{err}]" if err else ""), flush=True)
            textedit_close_untitled()
    return rows


def summarize(rows: list[dict]) -> str:
    lines = ["desktop_mac: the desktop tool on macOS (TextEdit, Calculator), live", ""]
    for stage in ("tool", "turn"):
        rs = [r for r in rows if r["stage"] == stage]
        if not rs:
            continue
        lines.append(f"{stage}: {sum(r['pass'] for r in rs)}/{len(rs)} passed "
                     f"(held-out {sum(r['pass'] for r in rs if r['held'])}/{sum(1 for r in rs if r['held'])}), "
                     f"median {statistics.median(r['seconds'] for r in rs):.0f}s a run")
        for task in dict.fromkeys(r["task"] for r in rs):
            t = [r for r in rs if r["task"] == task]
            extra = ""
            if stage == "tool":
                extra = f", Jev calls {statistics.median(r['jev_calls'] for r in t):.0f}"
            lines.append(f"  {task:18} {sum(r['pass'] for r in t)}/{len(t)}  median {statistics.median(r['seconds'] for r in t):.0f}s{extra}"
                         + ("  (held out)" if t[0]["held"] else ""))
            for r in t:
                if not r["pass"]:
                    lines.append(f"      rep {r['rep']}: {r['error'] or r['detail'][:160]}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", default="tool,turn")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("-k", default="", help="only tasks whose name contains any of these (comma-separated)")
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--limit", type=float, default=8, help="minutes per full turn")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--offline", action="store_true", help="the summary again from the saved raw results")
    _out.add_args(ap)
    a = ap.parse_args()
    out = _out.Out.of(a)
    if a.offline:
        rows = json.loads(out.read(RAW).read_text(encoding="utf-8"))
        print(summarize(rows))
        return 0
    if sys.platform != "darwin":
        print("this bench drives macOS apps; on Windows use evals/bench/desktop_tasks.py")
        return 2
    random.seed(a.seed)
    ks = [k.strip() for k in a.k.split(",") if k.strip()]
    keep = (lambda n: any(k in n for k in ks)) if ks else (lambda n: True)
    stages = a.stage.split(",")
    rows = []
    try:
        if "tool" in stages:
            rows += run_tool(a.reps, keep, a.holdout)
        if "turn" in stages:
            rows += run_turns(a.reps, keep, a.holdout, a.limit)
    finally:
        textedit_close_untitled()
        out.write(RAW).write_text(json.dumps(rows, indent=1), encoding="utf-8")
        text = summarize(rows)
        out.write(SUMMARY).write_text(text, encoding="utf-8")
        print("\n" + text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
