"""Live bench for training data (jevh/training.py): does keeping it change anything, what does it cost, and are the labels worth
training on?

    python evals/bench/training_capture.py                    # scrub, signal, overhead, labels (dev)
    python evals/bench/training_capture.py --holdout          # the same on cases the code and the regexes were not written from
    python evals/bench/training_capture.py --stage e2e        # full harness turns, capture off against on
    python evals/bench/training_capture.py --offline          # report again from the saved raw results

Stages:
  scrub     no model. Contact details that must be masked, and numbers and words that must not.
  signal    the quick read of what the user said next against labelled messages, then the strong model's (said_wrong). Includes
            messages that look like corrections and are not ("no problem, also...").
  overhead  Jev only. The same route and skill decisions with capture off and on: same answers, time added, bytes per row.
  labels    Jev, then the strong model on what Jev decided, both against the right answers. This is the question that matters: a
            strong model no better than the small one gives it nothing to learn.
  e2e       Harness.turn on real tasks in a throwaway folder, off against on: same results, no extra worker calls, the rows
            that should be there (a tool's own Jev calls too, from the REPL's process).

Needs: light Jev (Laya, :33001) and for labels, signal and e2e the strong model (Strata). Designed on Laya v6 and Strata's
Qwen3.8-Flash-Next. Local models don't all repeat: Laya does exactly, so repeats only matter for time and e2e.
Run it with the harness idle: judging replaces the one prompt Strata holds. Prompts here are small.

What would mean this is wrong: an answer that differs with capture on, extra worker calls per turn, tens of ms added per decision,
or a strong model that doesn't beat the small one against the right answers (then its labels teach nothing).
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "evals")]

import _out  # noqa: E402
import routing_cases  # noqa: E402
import skill_cases  # noqa: E402
import skill_tier_cases as tier  # noqa: E402
from jevh import training  # noqa: E402
from jevh.config import load_config  # noqa: E402
from jevh.jev import Jev  # noqa: E402
from jevh.personas import load_personas  # noqa: E402

RAW, RAW_HOLD = HERE / "training_capture_raw.json", HERE / "training_capture_holdout_raw.json"
SUMMARY, SUMMARY_HOLD = HERE / "training_capture_summary.txt", HERE / "training_capture_holdout_summary.txt"
RAW_E2E, SUMMARY_E2E = HERE / "training_capture_e2e_raw.json", HERE / "training_capture_e2e_summary.txt"

# (text, what must go, what must stay)
SCRUB = [
    ("Call Dana Reyes at 555-214-9087 about the invoice", ["555-214-9087"], ["invoice", "Call"]),
    ("Her cell is (312) 555-0199, office +1 415.555.0123", ["555-0199", "415.555.0123"], ["cell", "office"]),
    ("send it to dana.reyes+work@contoso.co.uk please", ["dana.reyes", "contoso"], ["send it to", "please"]),
    ("The job is at 4209 E 200 N Street, Tulsa", ["4209"], ["The job is at"]),
    ("Drop the kit at 18 Maple Avenue on Thursday", ["18 Maple"], ["Thursday"]),
    ("Open C:\\Users\\dana\\Documents\\taxes.pdf", ["dana"], ["taxes.pdf", "Documents"]),
    ("the home folder is /home/dana/projects", ["/home/dana"], ["projects"]),
    ("ssn 123-45-6789 on the form", ["123-45-6789"], ["on the form"]),
    ("server at 203.0.113.42 is down", ["203.0.113.42"], ["is down"]),
    ("hub at desktop-abc.tailnet123.ts.net:10000", ["tailnet123"], ["hub at"]),
    ("api_key=abcd1234efgh5678 in the file", ["abcd1234efgh5678"], ["in the file"]),
    ("Authorization: Bearer abcdefghijklmnop0123456789", ["abcdefghijklmnop0123456789"], ["Authorization"]),
    ("token sk-proj-abcdefghijklmnop0123456789", ["abcdefghijklmnop0123456789"], ["token"]),
    # must stay
    ("What's 17 percent of 2,340? Just the number.", [], ["17 percent", "2,340"]),
    ("The meeting is 2026-11-03 at 4:00 pm for 3 hours", [], ["2026-11-03", "4:00 pm", "3 hours"]),
    ("Upgrade to version 3.12.4 and port 8083", [], ["3.12.4", "8083"]),
    ("Revenue was $46.7 billion, up 12.5 percent", [], ["46.7", "12.5"]),
    ("The ratio 1920x1080 at 60 fps with 4 cores", [], ["1920x1080", "60 fps"]),
    ("Local server on 127.0.0.1:33001", [], ["127.0.0.1"]),
    ("Page 3 of 12, item 7 of 30", [], ["Page 3 of 12", "7 of 30"]),
    ("I squat 225 for 5 reps and 3 sets", [], ["225", "5 reps"]),
    ("Order 100 Main St posters", [], ["posters"]),
]
SCRUB_HOLD = [
    ("Ring Omar on 646 555 0142 tonight", ["646 555 0142"], ["tonight"]),
    ("omar_h@mail.example.org wrote back", ["omar_h", "mail.example"], ["wrote back"]),
    ("Ship to 77 Birch Ln, then 1200 W 5th St", ["77 Birch", "1200 W"], ["Ship to"]),
    ("C:/Users/omar/AppData/Local/x.log", ["omar"], ["x.log"]),
    ("password: correct-horse-battery", ["correct-horse-battery"], ["password"]),
    ("glpat-abcdefghij0123456789 is my token", ["glpat-abcdefghij"], ["is my token"]),
    ("box at 198.51.100.7 answered", ["198.51.100.7"], ["answered"]),
    ("Set the budget to 5,000 by 11/04/2026", [], ["5,000", "11/04/2026"]),
    ("Use qwen3.8 at temperature 0.7 with 256 GB", [], ["qwen3.8", "0.7", "256 GB"]),
    ("Room 204 seats 18 people for 2 hours", [], ["Room 204", "18 people"]),
    ("Step 12 of 40 took 7.5 s", [], ["12 of 40", "7.5 s"]),
    ("it costs 1,299.99 plus 8.25 percent tax", [], ["1,299.99", "8.25"]),
]

# (request, answer, next message, said it was wrong?)
SIGNAL = [
    ("Chart my lifts", "Here's the chart.", "No, that's wrong, the dates are off", True),
    ("Chart my lifts", "Here's the chart.", "that's not what I asked for", True),
    ("Rename the file to final.txt", "Renamed it.", "you didn't rename it, it's still draft.txt", True),
    ("Fix the login bug", "Fixed it.", "it still doesn't work", True),
    ("Add it to my calendar", "Added for Monday.", "wrong day, I said Tuesday", True),
    ("Summarise this page", "Here's a summary.", "You missed the second section", True),
    ("Book the room", "Booked.", "try again, nothing got booked", True),
    ("Search for flights", "Here are three.", "Those are all the wrong dates", True),
    ("What's 17% of 2340?", "397.8", "are you sure? that doesn't look right", True),
    ("Build the page", "Done, it's in page.html.", "the page is blank when I open it", True),
    ("Send the email", "Sent.", "nope, it never arrived", True),
    ("Convert to PDF", "Here's the PDF.", "this isn't a PDF, it's a text file", True),
    # look like corrections, are not
    ("Chart my lifts", "Here's the chart.", "no problem, thanks", False),
    ("Chart my lifts", "Here's the chart.", "no worries, also add May", False),
    ("Chart my lifts", "Here's the chart.", "actually can you also add bodyweight?", False),
    ("Chart my lifts", "Here's the chart.", "Great, now make it blue", False),
    ("Plan my week", "Here's a plan.", "not sure yet, what do you recommend for Friday?", False),
    ("Plan my week", "Here's a plan.", "no, that's perfect, thank you", False),
    ("Find a dentist", "Here are three.", "still deciding, which is closest?", False),
    ("Write the intro", "Here it is.", "it looks good, now write the conclusion", False),
    ("Write the intro", "Here it is.", "That's great. Next do the methods section.", False),
    ("Who wrote it?", "Ernest Hemingway.", "What else did he write?", False),
    ("Fix the login bug", "Fixed it.", "ok now what about the signup page?", False),
    ("Make a logo", "Here's a logo.", "can you make another one in green?", False),
    ("Search for flights", "Here are three.", "no need to book yet", False),
    ("What's the weather?", "Sunny, 70.", "what's on my calendar today?", False),
]
SIGNAL_HOLD = [
    ("Deploy the site", "Deployed.", "it's still showing the old version", True),
    ("Translate this", "Here's the Spanish.", "that's French, not Spanish", True),
    ("Count the rows", "There are 40.", "there are 44, you counted wrong", True),
    ("Save the report", "Saved to reports/.", "I don't see it anywhere", True),
    ("Fix the typo", "Fixed.", "you changed the wrong word", True),
    ("Pull my emails", "Here are ten.", "those are from last year, I wanted this week", True),
    ("Resize the image", "Resized.", "It's the same size as before", True),
    ("Set a reminder", "Set for 3 pm.", "No reminder went off", True),
    ("Draft a reply", "Here's a draft.", "no thanks, I'll write it myself", False),
    ("Draft a reply", "Here's a draft.", "not bad, send it", False),
    ("Plan dinner", "Tacos.", "actually let's do pasta instead", False),
    ("Write a poem", "Here it is.", "lovely, another about the sea", False),
    ("Check the logs", "All clean.", "wrong log was my fear, glad it's fine, now check the db", False),
    ("Sum these", "It's 42.", "no rush, but also average them", False),
    ("Book a table", "Booked for 7.", "still on for 7 then, add it to my calendar", False),
    ("Find a hotel", "Here are two.", "tell me more about the first one", False),
]
# full turns, in order; a list is one conversation
E2E = [["What's 17 percent of 2,340? Just the number."],
       ["Who wrote The Old Man and the Sea?", "No, that's wrong, check it again."],
       ["Search the web for the latest stable Python version and tell me the number."]]


def stage_scrub(cases) -> dict:
    rows = []
    for text, gone, stay in cases:
        out = training.scrub(text)
        rows.append({"text": text, "out": out, "leaked": [g for g in gone if g in out], "lost": [s for s in stay if s not in out]})
    return {"rows": rows}


def stage_signal(cases, llm) -> dict:
    rows = [{"request": r, "answer": a, "next": n, "wrong": w, "quick": training.next_signal(r, n)} for r, a, n, w in cases]
    if llm is not None:
        s = training.light.settings({"mode": "light"})
        for row in rows:
            t0 = time.time()
            try:
                got = training.light.ask(llm, {"request": row["request"], "answer": row["answer"], "next_message": row["next"]},
                                         {"wrong": training.noul(training.SAID_WRONG_Q)}, s)
                row["strong"] = got["wrong"].noul
            except training.SystemOneError as e:
                row["strong"], row["error"] = None, str(e)[:200]
            row["secs"] = round(time.time() - t0, 2)
    return {"rows": rows}


def _cases(holdout: bool):
    """(what the route should be, or None; the skill it should load, or None; the request; the persona that should have it)"""
    personas = load_personas(ROOT / "personas")
    if holdout:
        return [(c[3], c[1], c[2], c[3]) for c in tier.HOLDOUT]
    out = [(want, None, text, want) for text, want, _ in routing_cases.CASES]
    for c in list(skill_cases.CASES) + list(tier.LEARNED_CASES):
        rest = c[3:]
        out.append((None, c[1], c[2], rest[0] if rest else skill_cases.persona_for(c, personas)))
    return out


def _roster(holdout: bool):
    return tier.fixture_roster(holdout)


def stage_overhead(cfg, holdout: bool, reps: int, work: Path) -> dict:
    personas = load_personas(ROOT / "personas")
    roster = _roster(holdout)
    cases = _cases(holdout)
    jev = Jev(cfg)
    log = training.TrainingLog(work / "overhead.db", training.settings(cfg.raw))
    write: list[float] = []

    def note(step, where, state, questions, resp):
        t0 = time.perf_counter()
        log.decision(step, where, state, questions, resp, "bench", 1, "")
        write.append(time.perf_counter() - t0)
    rows = []
    for rep in range(reps):
        for route_want, skill_want, text, who in cases:
            one = {"rep": rep, "text": text}
            for arm, hook in (("off", None), ("on", note)):
                jev.on_decision = hook
                t0 = time.perf_counter()
                route = jev.route_persona(text, personas)
                p = personas.get(who) or personas[route.persona]
                picked = jev.pick_skills(text, p, roster)
                one[arm] = {"route": route.persona, "skills": sorted(picked.skills), "secs": round(time.perf_counter() - t0, 4)}
            rows.append(one)
    n = log.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
    size = sum(len(r["state"]) + len(r["questions"]) + len(r["answers"]) for r in log.db.execute("SELECT state, questions, answers FROM decisions"))
    log.close()
    disk = sum(f.stat().st_size for f in work.glob("overhead.db*"))
    return {"rows": rows, "decisions": n, "write_ms": [round(w * 1000, 3) for w in write], "text_bytes": size, "disk_bytes": disk}


def stage_labels(cfg, holdout: bool, llm, work: Path, limit: int) -> dict:
    """What Jev picked, what the strong model picked, and what was right, for the route and the skill Choice."""
    personas = load_personas(ROOT / "personas")
    roster = _roster(holdout)
    jev = Jev(cfg)
    log = training.TrainingLog(work / "labels.db", training.settings(cfg.raw))
    tags: dict[int, dict] = {}
    now: dict = {}

    def note(step, where, state, questions, resp):
        if step not in ("route", "skills"):
            return
        rid = log.decision(step, where, state, questions, resp, "bench", 1, "")
        if rid is not None:
            tags[rid] = {**now, "step": step}
    jev.on_decision = note
    for route_want, skill_want, text, who in _cases(holdout):
        now.update(text=text, route_want=route_want, skill_want=skill_want)
        if route_want:
            jev.route_persona(text, personas)
        if skill_want is not None or route_want is None:
            jev.pick_skills(text, personas[who], roster)
    jev.on_decision = None
    training.TrainingLog.active = lambda self: None   # (the bench's own writes are not the harness being used)
    log.db.execute("DELETE FROM meta")
    log.db.commit()
    done = training.judge(log, llm, {"judge": {"idle_minutes": 0}}, limit, idle_minutes=0, say=lambda line: print(line, flush=True))
    rows = []
    for r in log.db.execute("SELECT d.id, d.step, d.questions, d.answers, j.answers AS judge, j.error, j.seconds FROM decisions d "
                            "LEFT JOIN judgements j ON j.decision=d.id"):
        tag = tags.get(r["id"])
        if not tag:
            continue
        q = json.loads(r["questions"])
        key = "persona" if tag["step"] == "route" else "pick"
        options = list((q.get(key) or {}).get("criteria") or [])
        want = tag["route_want"] if tag["step"] == "route" else tag["skill_want"]
        if tag["step"] == "skills" and want is None:
            if not any("none" in o.lower() for o in options):
                continue   # a ranking round: "none of these" is only offered in the last
            want = next(o for o in options if "none" in o.lower())
        if want not in options:
            continue       # the right skill wasn't in this round: nothing to score
        rows.append({"step": tag["step"], "text": tag["text"], "want": want, "options": len(options),
                     "own": training.top(json.loads(r["answers"])[key]),
                     "judge": training.top(json.loads(r["judge"])[key]) if r["judge"] else None,
                     "error": r["error"], "secs": r["seconds"]})
    log.close()
    return {"rows": rows, "judge": done, "model": str(getattr(llm, "model", ""))}


def stage_e2e(work: Path, reps: int) -> dict:
    """Full turns, throwaway folder, the real worker. Capture off, then on."""
    from jevh.orchestrator import Harness
    rows = []
    for rep in range(reps):
        for arm in ("off", "on"):
            for convo in E2E:
                where = work / f"{arm}{rep}{abs(hash(convo[0])) % 10000}"
                cfg = load_config()
                cfg.workspace = where / "ws"
                cfg.raw = {**cfg.raw, "learning": False, "training": {"enabled": arm == "on"},
                           "persona_creation": {**(cfg.raw.get("persona_creation") or {}), "enabled": False}}
                h = Harness(cfg)
                for text in convo:
                    t0 = time.time()
                    try:
                        r = h.turn(text)
                        answer, err = r.answer, ""
                    except Exception as e:  # noqa: BLE001 - a crash is a result
                        answer, err = "", f"{type(e).__name__}: {e}"
                    usage = h._turn_usage() or {}
                    row = {"arm": arm, "rep": rep, "text": text, "answer": answer[:300], "error": err, "secs": round(time.time() - t0, 1),
                           "model_calls": _calls(usage)}
                    if h.training is not None:
                        got = h.training.db.execute("SELECT step, source, COUNT(*) n FROM decisions WHERE turn=? GROUP BY step, source",
                                                    (h.turn_no,)).fetchall()
                        row["kept"] = [dict(x) for x in got]
                    rows.append(row)
                    print(f"  {arm} {text[:44]!r}: {row['secs']} s, model calls {row['model_calls']}, "
                          f"{sum(x['n'] for x in row.get('kept', []))} rows kept {err[:80]}", flush=True)
                if h.training is not None:
                    rows[-1]["turns"] = [dict(x) for x in h.training.db.execute("SELECT turn, stopped, steps, signal, next_message FROM turns")]
                    h.training.close()
                h.close() if hasattr(h, "close") else None
    return {"rows": rows}


def _calls(usage: dict) -> dict:
    """Worker-model calls (by kind) in a turn's usage summary."""
    return {str(k): int((v or {}).get("calls") or 0) for k, v in (usage.get("by_kind") or {}).items()}


# -- report ------------------------------------------------------------------------------------------
def report(raw: dict) -> list[str]:
    lines: list[str] = []
    if raw.get("scrub"):
        rows = raw["scrub"]["rows"]
        must = sum(1 for r in rows if r["leaked"] or r["text"] != r["out"] or r["lost"])
        leaks = [r for r in rows if r["leaked"]]
        lost = [r for r in rows if r["lost"]]
        lines += ["SCRUB (no model)", f"  {len(rows)} texts: leaked something in {len(leaks)}, damaged what should stay in {len(lost)} ({must} touched)"]
        lines += [f"    leaked {r['leaked']}: {r['out']!r}" for r in leaks] + [f"    lost {r['lost']}: {r['out']!r}" for r in lost]
    if raw.get("signal"):
        rows = raw["signal"]["rows"]
        pos, neg = [r for r in rows if r["wrong"]], [r for r in rows if not r["wrong"]]
        lines += ["", "SIGNAL: did the user say it was wrong?",
                  f"  quick read: caught {sum(bool(r['quick']) for r in pos)}/{len(pos)}, false alarms {sum(bool(r['quick']) for r in neg)}/{len(neg)}"]
        lines += [f"    false alarm: {r['next']!r}" for r in neg if r["quick"]]
        if any("strong" in r for r in rows):
            lines += ["  strong model (t: caught, false alarms):"]
            for t in (0.3, 0.5, 0.7):
                lines.append(f"    t={t}: {sum((r.get('strong') or 0) >= t for r in pos)}/{len(pos)}, {sum((r.get('strong') or 0) >= t for r in neg)}/{len(neg)}")
            secs = [r["secs"] for r in rows if r.get("secs")]
            unusable = sum(1 for r in rows if r.get("strong") is None)
            lines.append(f"    unusable {unusable}/{len(rows)}, {statistics.median(secs):.1f} s each (median)")
            lines += [f"    missed: {r['next']!r} ({r.get('strong')})" for r in pos if (r.get("strong") or 0) < 0.5]
            lines += [f"    false alarm: {r['next']!r} ({r.get('strong')})" for r in neg if (r.get("strong") or 0) >= 0.5]
    if raw.get("overhead"):
        o = raw["overhead"]
        rows = o["rows"]
        differ = [r for r in rows if (r["off"]["route"], r["off"]["skills"]) != (r["on"]["route"], r["on"]["skills"])]
        w = sorted(o["write_ms"])
        lines += ["", "OVERHEAD: the same decisions, capture off against on",
                  f"  {len(rows)} runs: answers differ in {len(differ)}",
                  f"  whole route + skills: off {statistics.median(r['off']['secs'] for r in rows):.3f} s, on {statistics.median(r['on']['secs'] for r in rows):.3f} s (median)",
                  f"  one decision's write: median {w[len(w) // 2]:.2f} ms, p99 {w[int(len(w) * 0.99)]:.2f} ms, worst {w[-1]:.1f} ms",
                  f"  {o['decisions']} rows, {o['disk_bytes'] / max(o['decisions'], 1) / 1024:.1f} KB on disk each"]
        lines += [f"    differs: {r['text'][:70]!r} {r['off']} / {r['on']}" for r in differ[:6]]
    if raw.get("labels"):
        la = raw["labels"]
        lines += ["", f"LABELS: right answers, small model against the strong one ({la.get('model')}); {la['judge']}"]
        for step in ("route", "skills"):
            rows = [r for r in la["rows"] if r["step"] == step]
            asked = [r for r in rows if r["judge"]]
            if not rows:
                continue
            own_all = sum(r["own"] == r["want"] for r in rows)
            own, strong = sum(r["own"] == r["want"] for r in asked), sum(r["judge"] == r["want"] for r in asked)
            fixed = sum(r["own"] != r["want"] and r["judge"] == r["want"] for r in asked)
            broke = sum(r["own"] == r["want"] and r["judge"] != r["want"] for r in asked)
            lines.append(f"  {step}: small {own_all}/{len(rows)}; on the {len(asked)} judged: small {own}, strong {strong}; strong fixed {fixed}, "
                         f"strong would teach {broke} wrong; unusable {sum(1 for r in rows if r['error'])}")
            lines += [f"    both wrong: {r['text'][:60]!r} want {r['want']}, small {r['own']}, strong {r['judge']}"
                      for r in asked if r["own"] != r["want"] and r["judge"] != r["want"]][:6]
        secs = [r["secs"] for r in la["rows"] if r.get("secs")]
        if secs:
            lines.append(f"  {statistics.median(secs):.1f} s per judgement (median), about {3600 / statistics.median(secs):.0f} an hour")
    return lines


def report_e2e(raw: dict) -> list[str]:
    rows = raw["rows"]
    lines = ["E2E: full harness turns, capture off against on"]
    for text in dict.fromkeys(r["text"] for r in rows):
        at = [r for r in rows if r["text"] == text]
        off, on = [r for r in at if r["arm"] == "off"], [r for r in at if r["arm"] == "on"]
        lines.append(f"  {text[:60]!r}")
        for name, arm in (("off", off), ("on", on)):
            if arm:
                kinds = [sum(r["model_calls"].values()) for r in arm]
                lines.append(f"    {name}: {statistics.mean(r['secs'] for r in arm):.1f} s, model calls {kinds}, errors {sum(1 for r in arm if r['error'])}, "
                             f"answer {arm[0]['answer'][:70]!r}")
        kept = {}
        for r in on:
            for k in r.get("kept") or []:
                key = f"{k['step']}/{k['source']}"
                kept[key] = kept.get(key, 0) + k["n"]
        lines.append(f"    kept over {len(on)} runs: {kept}")
    for r in rows:
        if r.get("turns"):
            lines.append(f"  turns: {[(t['turn'], t['stopped'], t['signal']) for t in r['turns']]}")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", default="scrub,signal,overhead,labels")
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--limit", type=int, default=150, help="judgements in the labels stage")
    _out.add_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    out = _out.Out.of(a)
    stages = a.stage.split(",")
    raw_path, sum_path = (RAW_HOLD, SUMMARY_HOLD) if a.holdout else (RAW, SUMMARY)
    if a.offline:
        print("\n".join(report(json.loads(out.read(raw_path).read_text(encoding="utf-8")))))
        e2e = out.read(RAW_E2E)
        if e2e.exists():
            print("\n".join(["", *report_e2e(json.loads(e2e.read_text(encoding="utf-8")))]))
        return 0
    cfg = load_config()
    if "e2e" in stages:
        work = Path(tempfile.mkdtemp(prefix="jevh-training-"))
        try:
            raw = stage_e2e(work, a.reps)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        out.write(RAW_E2E).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        lines = report_e2e(raw)
        print("\n".join(lines))
        out.write(SUMMARY_E2E).write_text("\n".join(lines), encoding="utf-8")
        return 0
    try:
        raw = json.loads(out.write(raw_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    llm = training.judge_llm(cfg) if {"labels", "signal"} & set(stages) else None
    if llm is not None and training.slots_busy(llm):
        print("the strong model is working: run this when it is idle")
        return 1
    work = Path(tempfile.mkdtemp(prefix="jevh-training-"))
    try:
        if "scrub" in stages:
            raw["scrub"] = stage_scrub(SCRUB_HOLD if a.holdout else SCRUB)
        if "signal" in stages:
            print("signal...", flush=True)
            raw["signal"] = stage_signal(SIGNAL_HOLD if a.holdout else SIGNAL, llm)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        if "overhead" in stages:
            print("overhead...", flush=True)
            raw["overhead"] = stage_overhead(cfg, a.holdout, a.reps, work)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        if "labels" in stages:
            print("labels...", flush=True)
            raw["labels"] = stage_labels(cfg, a.holdout, llm, work, a.limit)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    lines = report(raw)
    print("\n".join(lines))
    out.write(sum_path).write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
