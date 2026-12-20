"""The studio: a big job done the way a studio does it, on the local models (docs/architecture/27-studio.md).

    paragon studio new "<request>" [--candidates 3] [--minutes 30] [--rounds 2] [--yes]   plan it, ask for GPU time, book it
    paragon studio run <job> [--minutes M]                                              work it now, for at most M minutes
    paragon studio status [<job>]                                                       what each job has made and how it measured

A job goes through four stages, saved after every step in workspace/studio/<job>/studio.json, so a job stopped by the end
of its booking carries on in the next one:

  1. candidates  N separate attempts, each in a folder of its own, each told what the earlier ones chose so they differ.
                 Each attempt first writes DONE.md (what the finished thing does, as checks a person could run).
  2. measure     each attempt is measured by a checker that comes from the harness, never from the worker: a kit game
                 by the player bot (jevh/playbot.py, real keys only), anything else by the job's own check command.
  3. fix         the best attempt gets the checker's findings back, a round at a time; a round that measures worse is
                 undone (the attempt's folder is restored from before the round).
  4. done        the best attempt is copied to <job>/final.

Time: the studio never takes the GPUs unasked. `new` estimates the minutes, finds the next free slot on the Calendar (no
other task within it), asks, and books it as a Calendar task whose prompt is `/studio run <job> --minutes M`; the
Calendar's runner then starts it (jevh/calendar.py hands that prompt here) and the run stops at the end of its booking.
A run that ends with work left asks for more time with a new booking in the next free slot (`needs_time`).

Local first: every model call is a harness turn on the user's own models. Nothing here calls a cloud model.
Status: built and tested offline (tests/test_studio.py, scripted models); NOT run live yet.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
KITS = ROOT / "kits"
DEFAULTS = {"candidates": 3, "candidate_minutes": 30, "fix_rounds": 2, "fix_minutes": 20, "slot_gap_minutes": 30}
KIT_FOR = (("side", re.compile(r"side[- ]?scroll|platformer|metroidvania", re.I)),
           ("topdown", re.compile(r"top[- ]?down|roguelite|roguelike|twin[- ]?stick|dungeon crawler", re.I)))
KIT_NAME = {"side": "side-scroller", "topdown": "top-down"}
VERDICT_SCORE = {"broken": 0.25, "unverified": 0.6, "playable": 1.0}
NOTE_CAP = 1500


# ---------------------------------------------------------------- jobs
def studio_dir(workspace: Path) -> Path:
    return Path(workspace) / "studio"


def kit_for(request: str) -> str | None:
    for kind, rx in KIT_FOR:
        if rx.search(request) and (KITS / kind / "kit").is_dir():
            return kind
    return None


def new_job(workspace: Path, request: str, *, candidates: int | None = None, minutes: float | None = None,
            rounds: int | None = None, check: str = "", now: float | None = None) -> dict:
    now = now or time.time()
    slug = re.sub(r"[^a-z0-9]+", "-", request.lower()).strip("-")[:32] or "job"
    jid = f"{datetime.fromtimestamp(now):%Y%m%d-%H%M%S}-{slug}"
    job = {"id": jid, "request": request, "created": now, "kit": kit_for(request), "check": check,
           "candidates": int(candidates or DEFAULTS["candidates"]), "candidate_minutes": float(minutes or DEFAULTS["candidate_minutes"]),
           "fix_rounds": DEFAULTS["fix_rounds"] if rounds is None else int(rounds), "fix_minutes": DEFAULTS["fix_minutes"],
           "stage": "candidates", "made": [], "best": None, "rounds_done": 0, "bookings": [], "log": []}
    (studio_dir(workspace) / jid).mkdir(parents=True, exist_ok=True)
    save(workspace, job)
    return job


def save(workspace: Path, job: dict) -> None:
    p = studio_dir(workspace) / job["id"] / "studio.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=1), encoding="utf-8")
    tmp.replace(p)


def load(workspace: Path, jid: str) -> dict:
    p = studio_dir(workspace) / jid / "studio.json"
    if not p.is_file():
        matches = [d.name for d in studio_dir(workspace).glob(f"*{jid}*") if (d / "studio.json").is_file()]
        if len(matches) != 1:
            raise SystemExit(f"no studio job {jid!r}" + (f" (it could be any of {', '.join(matches)})" if matches else ""))
        p = studio_dir(workspace) / matches[0] / "studio.json"
    return json.loads(p.read_text(encoding="utf-8"))


def jobs(workspace: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(studio_dir(workspace).glob("*/studio.json"))]


def _log(job: dict, text: str) -> None:
    job["log"].append({"t": time.time(), "text": text[:400]})
    job["log"] = job["log"][-200:]


def minutes_left(job: dict) -> float:
    """The GPU minutes the rest of the job needs."""
    todo = max(0, job["candidates"] - len(job["made"])) * job["candidate_minutes"]
    if job["stage"] != "done":
        todo += max(0, job["fix_rounds"] - job["rounds_done"]) * job["fix_minutes"]
    return todo


# ---------------------------------------------------------------- the checker (never written by the worker)
def measure(job: dict, folder: Path, log: Callable[[str], None] = lambda s: None) -> dict:
    """-> {score 0..1, verdict, findings: [str]} for one attempt's folder."""
    if job.get("kit"):
        game = folder / "game" / "index.html"
        if not game.is_file():
            return {"score": 0.0, "verdict": "missing", "findings": ["game/index.html was not made"]}
        from . import playbot
        try:
            r = playbot.run(folder, job["kit"] if job["kit"] in ("side", "topdown") else "topdown", log=log)
        except Exception as e:  # noqa: BLE001 - a bot crash is not the attempt's fault
            return {"score": VERDICT_SCORE["unverified"], "verdict": "unverified", "findings": [f"the player bot crashed: {e}"]}
        found = bot_findings(r) + copied(job["kit"], folder)
        verdict = r["verdict"]
        if verdict == "playable" and found:            # it plays, but it is not this game's own work yet
            verdict = "unverified"
        return {"score": VERDICT_SCORE[verdict], "verdict": verdict, "findings": found}
    if job.get("check"):
        try:
            p = subprocess.run(job["check"], shell=True, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        except subprocess.TimeoutExpired:
            return {"score": 0.0, "verdict": "broken", "findings": ["the check command ran for over 10 minutes"]}
        tail = (p.stdout + p.stderr)[-NOTE_CAP:]
        m = re.search(r"(\d+) passed", tail)
        f = re.search(r"(\d+) failed", tail)
        if m or f:
            ok, bad = int(m.group(1)) if m else 0, int(f.group(1)) if f else 0
            score = ok / max(1, ok + bad)
        else:
            score = 1.0 if p.returncode == 0 else 0.0
        return {"score": round(score, 3), "verdict": "playable" if p.returncode == 0 else "broken",
                "findings": [] if p.returncode == 0 else [f"`{job['check']}` failed:\n{tail}"]}
    return {"score": VERDICT_SCORE["unverified"], "verdict": "unverified", "findings": []}


BOT_SAYS = {
    "boots": "From the title screen, Enter / Space / a click did not get to play (state never became a playing state).",
    "errors": "The page threw errors, or the game logged its own errors in window.__game.errors: {detail}",
    "visible": "The screen is blank or nearly black while playing, or nothing on it changes.",
    "combat": "Attacking enemies with the real keys for over a minute did not kill one (or an enemy held NaN): {detail}",
    "boss": "Attacking the boss did not lower its health: {detail}",
}


def bot_findings(r: dict) -> list[str]:
    out = []
    for c in r.get("failed", []):
        d = r.get(c) or {}
        detail = json.dumps({k: v for k, v in d.items() if k != "pass"})[:300]
        out.append(BOT_SAYS.get(c, c + ": {detail}").format(detail=detail))
    return out


# ---------------------------------------------------------------- prompts
DONE_FIRST = ("Before anything else, write DONE.md in the project folder: its first line is the one-line pitch (the name and "
              "what makes it this one), then what the finished thing does, as a short list of checks a person could run on "
              "it. Then build it, and keep a version that works saved at every step, so stopping at any point leaves "
              "something that runs.")


def kit_note(kind: str, folder: Path) -> str:
    sep = "\\" if "\\" in str(folder) else "/"
    if kind == "top-down":
        what = ("a finished, tested engine (controls with rebinding, mouse and keyboard aiming, rooms with doors that lock until "
                "cleared, floors made from room templates, five enemy behaviours, a boss framework, upgrades, every menu, sound, "
                "saving and the test hooks)")
        files = (f"(game{sep}content{sep}config.js, art.js, enemies.js, rooms.js, boss.js and upgrades.js); start from a copy of "
                 f"kit{sep}examples{sep}tinycrypt{sep}game")
        spend = "the theme and the art, the room templates, the floors, the enemies, the boss, the upgrades, the feel numbers"
    else:
        return (f"Build it on the side-scroller kit already in {folder}{sep}kit: a finished, tested engine (controls with rebinding, "
                f"physics, combat, five enemy behaviours, a boss framework, every menu, sound, saving and the test hooks). It draws "
                f"NO art. {folder}{sep}game already runs: it is a starter with placeholder levels and an empty art file, so where "
                f"art is missing it shows a magenta box saying what it is, and window.__game.errors lists every missing piece. "
                f"Your job is the game's content, in game{sep}content: config.js (title, palette, feel numbers, story), levels.js "
                f"(your own enemies, levels and boss; the starter's are Tiny Tower's, replace them) and art.js (draw every piece "
                f"listed at its top, in this game's own style, in code). Keep the game running after every step: change a little, "
                f"open it, check window.__game.errors, go on. Do not copy art or levels from kit{sep}examples (a checker compares "
                f"them), and do not change anything in kit{sep}: if the kit cannot do something you need, do it in your content and "
                f"say so in NOTES.md. kit{sep}README.md says what every field does; read the parts you need, when you need them. "
                f"kit{sep}tools{sep}release.py makes the store page, screenshots, capsule and the zip.")
    return (f"Build it on the {kind} kit already in {folder}{sep}kit: {what}. Read kit{sep}README.md "
            f"first, then make the game by writing its content {files}. Do not change anything in kit{sep}: if the kit cannot do "
            f"something you need, do it in your content and say so in NOTES.md. Spend your time on what makes this game yours: "
            f"{spend}. kit{sep}tools{sep}release.py makes the store page, screenshots, capsule and the zip.")


def setup_kit(kind: str, folder: Path) -> None:
    """The kit's engine, README, contract, examples and tools in folder/kit (the examples' paths rewritten for it)."""
    src, dest = KITS / kind, folder / "kit"
    shutil.copytree(src / "kit", dest, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(src / "README.md", dest / "README.md")
    shutil.copy(KITS / "CONTRACT.md", dest / "CONTRACT.md")
    for sub in ("examples", "tools"):
        shutil.copytree(src / sub, dest / sub, ignore=shutil.ignore_patterns("__pycache__", "release"))
    for html in (dest / "examples").rglob("index.html"):
        html.write_text(html.read_text(encoding="utf-8").replace("../../../kit/", "../../../"), encoding="utf-8")
    starter = src / "starter" / "game"
    if starter.is_dir() and not (folder / "game").exists():   # a game that runs from the first minute (kits/side/starter)
        shutil.copytree(starter, folder / "game")
        html = folder / "game" / "index.html"
        html.write_text(html.read_text(encoding="utf-8").replace("../../kit/", "../kit/"), encoding="utf-8")


COPY_AT = 0.6      # an attempt's art.js or levels.js this similar to an example's (or the starter's) is a copy


def copied(kind: str, folder: Path) -> list[str]:
    """Findings for content left as the starter's or copied from the kit's examples (difflib's ratio, line by line)."""
    import difflib
    out = []
    mine_dir = folder / "game" / "content"
    refs = [KITS / kind / "starter" / "game" / "content"] + [d / "game" / "content" for d in sorted((KITS / kind / "examples").glob("*"))]
    names = sorted(f.name for f in (KITS / kind / "starter" / "game" / "content").glob("*.js")) or ["art.js", "levels.js"]
    for name in names:
        mine = mine_dir / name
        if not mine.is_file():
            continue
        a = mine.read_text(encoding="utf-8", errors="replace").splitlines()
        for ref in refs:
            r = ref / name
            if not r.is_file() or (ref.parent.parent.name == "starter" and name == "art.js"):
                continue
            ratio = difflib.SequenceMatcher(None, a, r.read_text(encoding="utf-8", errors="replace").splitlines(), autojunk=False).ratio()
            if ratio >= COPY_AT:
                where = "the starter's" if ref.parent.parent.name == "starter" else f"kit/examples/{ref.parent.parent.name}'s"
                out.append(f"game/content/{name} is {ratio:.0%} the same as {where}: make this game's own {name[:-3]}")
                break
    return out


def pitch(folder: Path) -> str:
    p = folder / "DONE.md"
    if not p.is_file():
        return ""
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:160]
    return ""


def candidate_prompt(job: dict, folder: Path, n: int) -> str:
    parts = [job["request"], f"Put the project in {folder}.", DONE_FIRST]
    if job.get("kit"):
        parts.append(kit_note(KIT_NAME.get(job["kit"], job["kit"]), folder))
    taken = [m["pitch"] for m in job["made"] if m.get("pitch")]
    if taken:
        parts.append(f"This is attempt {n} of {job['candidates']}. Other attempts already chose these, so make yours clearly "
                     "different (another idea, theme and look, not a variation):\n" + "\n".join(f"- {t}" for t in taken))
    return "\n\n".join(parts)


def fix_prompt(job: dict, folder: Path, m: dict) -> str:
    lines = [f"The project in {folder} was measured by a checker that plays it with real input (it is not yours to edit "
             f"or to see). It scored {m['score']:.2f} ({m['verdict']}). What it found:"]
    lines += [f"- {f}" for f in m["findings"]] or ["- nothing failed; it could not check some parts (they hide their state)."]
    lines.append("Fix what it found, in the game itself, without debug shortcuts. Keep everything that works. Then make the "
                 "rest better where it is weakest against DONE.md. Do not change anything in kit/.")
    return "\n".join(lines)


# ---------------------------------------------------------------- running
class OutOfTime(Exception):
    pass


def _turn(make_harness: Callable[[], Any], prompt: str, minutes: float, left: float, cancel=None) -> dict:
    """One harness turn on a fresh session, stopped at whichever comes first: its own minutes, the booking's end (`left`
    seconds away), or Stop."""
    if left < 60:
        raise OutOfTime()
    h = make_harness()
    t = threading.Timer(min(minutes * 60, left), h.cancel)
    t.daemon = True
    t.start()
    done = threading.Event()

    def watch() -> None:
        while cancel is not None and not done.is_set():
            if cancel.wait(0.5):
                h.cancel()
                return
    threading.Thread(target=watch, name="studio-stop", daemon=True).start()
    t0 = time.time()
    try:
        r = h.turn(prompt)
    finally:
        t.cancel()
        done.set()
    return {"seconds": round(time.time() - t0), "answer": (getattr(r, "answer", "") or "")[:600],
            "cancelled": bool(getattr(r, "cancelled", False)), "session": getattr(h, "session", "")}


def run(workspace: Path, job: dict, make_harness: Callable[[], Any], minutes: float,
        measure_fn: Callable[[dict, Path], dict] | None = None, now: Callable[[], float] = time.time, cancel=None) -> dict:
    """Work the job for at most `minutes`: -> {status: done | needs_time | stopped, minutes_left}. Saves after every step."""
    measure_fn = measure_fn or measure
    deadline = now() + minutes * 60
    base = studio_dir(workspace) / job["id"]
    job["stage"] = job.get("stage") or "candidates"
    try:
        while True:
            if cancel is not None and cancel.is_set():
                _log(job, "stopped")
                save(workspace, job)
                return {"status": "stopped", "minutes_left": minutes_left(job)}
            if job["stage"] == "candidates":
                if len(job["made"]) >= job["candidates"]:
                    job["stage"] = "fix"
                    continue
                n = len(job["made"]) + 1
                folder = base / f"attempt-{n}"
                if folder.exists():
                    shutil.rmtree(folder)
                folder.mkdir(parents=True)
                if job.get("kit"):
                    setup_kit(job["kit"], folder)
                if deadline - now() < job["candidate_minutes"] * 60 * 0.5:   # not even half an attempt's time left
                    raise OutOfTime()
                t = _turn(make_harness, candidate_prompt(job, folder, n), job["candidate_minutes"], deadline - now(), cancel)
                if cancel is not None and cancel.is_set():
                    continue                       # (a stopped attempt is not measured: it is made again next time)
                m = measure_fn(job, folder)
                job["made"].append({"n": n, "folder": folder.name, "pitch": pitch(folder), **m, "seconds": t["seconds"],
                                    "session": t["session"], "rounds": []})
                _log(job, f"attempt {n}: {m['verdict']} {m['score']:.2f} in {t['seconds']} s: {pitch(folder) or '(no DONE.md)'}")
            elif job["stage"] == "fix":
                best = max(job["made"], key=lambda x: (x["score"], -x["n"])) if job["made"] else None
                job["best"] = best["n"] if best else None
                if best is None or job["rounds_done"] >= job["fix_rounds"]:
                    job["stage"] = "done"
                    continue
                if deadline - now() < job["fix_minutes"] * 60 * 0.5:
                    raise OutOfTime()
                folder = base / best["folder"]
                keep = base / f".before-round-{job['rounds_done'] + 1}"
                if keep.exists():
                    shutil.rmtree(keep)
                shutil.copytree(folder, keep)
                t = _turn(make_harness, fix_prompt(job, folder, best), job["fix_minutes"], deadline - now(), cancel)
                if cancel is not None and cancel.is_set():
                    shutil.rmtree(folder)
                    shutil.copytree(keep, folder)
                    shutil.rmtree(keep, ignore_errors=True)
                    continue
                m = measure_fn(job, folder)
                job["rounds_done"] += 1
                kept = m["score"] >= best["score"]
                if not kept:                       # it got worse: put the attempt back as it was
                    shutil.rmtree(folder)
                    shutil.copytree(keep, folder)
                else:
                    best.update({k: m[k] for k in ("score", "verdict", "findings")})
                shutil.rmtree(keep, ignore_errors=True)
                best["rounds"].append({"score": m["score"], "verdict": m["verdict"], "kept": kept, "seconds": t["seconds"]})
                _log(job, f"fix round {job['rounds_done']} on attempt {best['n']}: {m['verdict']} {m['score']:.2f}"
                          + ("" if kept else " (worse: undone)"))
            else:   # done
                best = next((x for x in job["made"] if x["n"] == job.get("best")), None)
                if best is not None:
                    final = base / "final"
                    if final.exists():
                        shutil.rmtree(final)
                    shutil.copytree(base / best["folder"], final)
                _log(job, f"done: attempt {job.get('best')} is final")
                save(workspace, job)
                return {"status": "done", "minutes_left": 0, "best": job.get("best")}
            save(workspace, job)
    except OutOfTime:
        _log(job, f"the booking ran out with about {minutes_left(job):.0f} GPU minutes of work left")
        save(workspace, job)
        return {"status": "needs_time", "minutes_left": minutes_left(job)}


# ---------------------------------------------------------------- GPU time on the Calendar
def free_slot(cal, minutes: float, now: float, gap: float | None = None, horizon_days: int = 7) -> float:
    """The earliest start, from five minutes from now, at which no Calendar task is due within the block (nor `gap`
    minutes either side: a task runs for a while). Studio bookings count as busy for their whole length."""
    gap = (DEFAULTS["slot_gap_minutes"] if gap is None else gap) * 60
    busy: list[tuple[float, float]] = []
    for ev in cal.events():
        if not ev.get("due") or ev.get("status") not in ("scheduled", "running"):
            continue
        m = re.search(r"/studio run \S+ --minutes (\d+(?:\.\d+)?)", ev.get("prompt") or "")
        length = float(m.group(1)) * 60 if m else 0
        busy.append((ev["due"] - gap, ev["due"] + length + gap))
    start = now + 300
    start = start - start % 300 + 300             # (on a five-minute mark)
    end_search = now + horizon_days * 86400
    while start < end_search:
        clash = [b for b in busy if b[0] < start + minutes * 60 and start < b[1]]
        if not clash:
            return start
        start = max(b[1] for b in clash)
        start = start - start % 300 + (300 if start % 300 else 0)
    raise ValueError(f"no free {minutes:.0f}-minute slot on the Calendar in the next {horizon_days} days")


def book(cal, job: dict, start: float, minutes: float) -> dict:
    when = datetime.fromtimestamp(start)
    title = (pitch_or_request(job))[:44]
    ev = cal.add(f"Studio: {title}", f"/studio run {job['id']} --minutes {int(round(minutes))}",
                 on=when.date().isoformat(), at=when.strftime("%H:%M"))
    job["bookings"].append({"event": ev["id"], "start": start, "minutes": minutes})
    return ev


def pitch_or_request(job: dict) -> str:
    best = next((x for x in job["made"] if x["n"] == job.get("best")), None)
    return (best or {}).get("pitch") or job["request"]


def ask_text(job: dict, start: float, minutes: float) -> str:
    when = datetime.fromtimestamp(start)
    day = "today" if when.date() == datetime.now().date() else ("tomorrow" if when.date() == (datetime.now() + timedelta(days=1)).date()
                                                               else when.strftime("%A %d %B"))
    return (f"The studio wants the GPUs for about {minutes:.0f} minutes ({job['candidates']} attempts of {job['candidate_minutes']:.0f} "
            f"min, then {job['fix_rounds']} fix rounds of {job['fix_minutes']:.0f} min), {day} from {when:%H:%M}. While it runs, "
            f"chat and other Calendar tasks wait. Book it?")


CALENDAR_RE = re.compile(r"^\s*/studio\s+run\s+(\S+)(?:\s+--minutes\s+(\d+(?:\.\d+)?))?\s*$")


def from_calendar(prompt: str, workspace: Path, make_harness: Callable[[], Any], cal=None, cancel=None) -> dict | None:
    """The Calendar's hook: a task whose prompt is `/studio run <job> --minutes M` runs the job for its booking
    (-> {status, answer, error}); any other prompt -> None. Work left over books the next free slot (asking ahead was done
    when the job was booked: a follow-up booking is shown on the Calendar, where it can be moved or removed)."""
    m = CALENDAR_RE.match(prompt or "")
    if not m:
        return None
    try:
        job = load(workspace, m.group(1))
        minutes = float(m.group(2) or minutes_left(job) or 30)   # (the booking is the limit, not calendar.timeout_minutes)
        r = run(workspace, job, make_harness, minutes, cancel=cancel)
        answer = summary(job, workspace)
        if r["status"] == "needs_time" and cal is not None:
            start = free_slot(cal, r["minutes_left"], time.time())
            book(cal, job, start, r["minutes_left"])
            save(workspace, job)
            answer += f"\n\nWork is left: booked {r['minutes_left']:.0f} more minutes on {datetime.fromtimestamp(start):%a %H:%M} (move or remove it on the Calendar)."
        return {"status": "ok", "answer": answer, "error": ""}
    except SystemExit as e:
        return {"status": "error", "answer": "", "error": str(e)}
    except Exception as e:  # noqa: BLE001 - a broken job is an error run, not a crashed runner
        return {"status": "error", "answer": "", "error": f"{type(e).__name__}: {e}"}


def summary(job: dict, workspace: Path | None = None) -> str:
    lines = [f"Studio job {job['id']} ({job['stage']}): {job['request'][:120]}"]
    for x in job["made"]:
        star = " <- best" if x["n"] == job.get("best") else ""
        rounds = "".join(f", round {i + 1}: {r['score']:.2f}{'' if r['kept'] else ' undone'}" for i, r in enumerate(x["rounds"]))
        lines.append(f"  attempt {x['n']}: {x['verdict']} {x['score']:.2f}{rounds}  {x.get('pitch') or ''}{star}")
    if job["stage"] == "done":
        lines.append(f"  final: {studio_dir(workspace) / job['id'] / 'final'}" if workspace else "  final: <job>/final")
    else:
        lines.append(f"  about {minutes_left(job):.0f} GPU minutes of work left")
    return "\n".join(lines)


# ---------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="paragon studio", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("new")
    a.add_argument("request")
    a.add_argument("--candidates", type=int)
    a.add_argument("--minutes", type=float, help="minutes per attempt")
    a.add_argument("--rounds", type=int, help="fix rounds on the best attempt")
    a.add_argument("--check", default="", help="a command that checks an attempt (run in its folder), for jobs without a kit")
    a.add_argument("--yes", action="store_true", help="book the slot without asking")
    a.add_argument("--now", action="store_true", help="do not book: run it now (you are giving it the GPUs)")
    r = sub.add_parser("run")
    r.add_argument("job")
    r.add_argument("--minutes", type=float)
    s = sub.add_parser("status")
    s.add_argument("job", nargs="?")
    args = ap.parse_args(argv)

    from .config import load_config
    cfg = load_config()
    ws = Path(cfg.workspace)

    def make():
        from .orchestrator import Harness
        return Harness(cfg)

    if args.cmd == "status":
        for j in ([load(ws, args.job)] if args.job else jobs(ws)):
            print(summary(j, ws))
        return 0
    if args.cmd == "new":
        job = new_job(ws, args.request, candidates=args.candidates, minutes=args.minutes, rounds=args.rounds, check=args.check)
        need = minutes_left(job)
        print(f"job {job['id']}: kit {job['kit'] or 'none'}, checker {'player bot' if job['kit'] else (args.check or 'none (unverified)')}")
        if args.now:
            run(ws, job, make, need)
            print(summary(job, ws))
            return 0
        from .calendar import Calendar
        cal = Calendar(ws / "calendar.db")
        start = free_slot(cal, need, time.time())
        print(ask_text(job, start, need))
        if not args.yes and input("[y/N] ").strip().lower() not in ("y", "yes"):
            print(f"not booked; book it later with: paragon studio run {job['id']} (now) or a Calendar task "
                  f"'/studio run {job['id']} --minutes {need:.0f}'")
            return 0
        ev = book(cal, job, start, need)
        save(ws, job)
        print(f"booked: Calendar task {ev['id']} on {ev['date']} {ev['time']}")
        return 0
    job = load(ws, args.job)
    res = run(ws, job, make, args.minutes or minutes_left(job) or 30)
    print(summary(job, ws))
    return 0 if res["status"] == "done" else 3


if __name__ == "__main__":
    sys.exit(main())
