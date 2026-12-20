"""The studio (jevh/studio.py): attempts, measuring, fix rounds, saving and resuming, Stop, and GPU time on the Calendar.
Offline: a scripted harness stands in for the models and a scripted checker for the player bot. (Against live models:
`python evals/bench/teams.py --arms single_kit,owner_kit` for the kit, and the studio bench when it lands.)"""
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from jevh import studio
from jevh.calendar import Calendar, run_event


class FakeHarness:
    """Writes DONE.md and a score file into the folder the prompt names. `script(prompt, folder, n)` says what it does."""
    made = []

    def __init__(self, ws: Path, script):
        self.cfg = SimpleNamespace(workspace=ws)
        self.session = f"s{len(FakeHarness.made) + 1}"
        self.script, self.cancelled = script, False
        FakeHarness.made.append(self)

    def cancel(self):
        self.cancelled = True

    def turn(self, prompt, force=None):
        m = re.search(r"(?:Put the project in|The project in) (.+?)(?:\.\n|\.$| was measured)", prompt, re.M)
        folder = Path(m.group(1))
        self.script(prompt, folder, len(FakeHarness.made))
        return SimpleNamespace(answer="did it", cancelled=self.cancelled, tasks=[])


def score_file(job, folder):
    """A checker that reads score.txt (what the fake 'made')."""
    p = folder / "score.txt"
    s = float(p.read_text()) if p.is_file() else 0.0
    return {"score": s, "verdict": "playable" if s >= 1 else "broken", "findings": [] if s >= 1 else [f"scored {s}"]}


@pytest.fixture(autouse=True)
def _reset():
    FakeHarness.made = []


def _job(tmp_path, request="Make a website for a bakery", **kw):
    return studio.new_job(tmp_path, request, **kw)


def test_the_kit_is_picked_from_the_request():
    assert studio.kit_for("Make a polished 2D side-scrolling action game") == "side"
    assert studio.kit_for("a platformer about a lighthouse keeper") == "side"
    assert studio.kit_for("Make a website for a bakery") is None
    assert studio.kit_for("a top-down roguelite") == "topdown"
    assert studio.kit_for("a twin-stick dungeon crawler about moths") == "topdown"
    assert studio.kit_note("top-down", Path("/x")).startswith("Build it on the top-down kit")


def test_attempts_differ_then_the_best_is_fixed_and_a_worse_round_is_undone(tmp_path):
    scores = iter([0.25, 0.6, 0.25])
    prompts = []

    def script(prompt, folder, n):
        prompts.append(prompt)
        if "was measured" in prompt:          # a fix round: the first makes it better, the second worse
            (folder / "score.txt").write_text("1.0" if len(prompts) == 4 else "0.1")
            (folder / "game.txt").write_text(f"round {len(prompts)}")
            return
        (folder / "DONE.md").write_text(f"# Pitch {n}: idea number {n}\n- it opens\n")
        (folder / "score.txt").write_text(str(next(scores)))
        (folder / "game.txt").write_text("first")
    job = _job(tmp_path, candidates=3, minutes=5, rounds=2)
    r = studio.run(tmp_path, job, lambda: FakeHarness(tmp_path, script), 120, measure_fn=score_file)
    assert r["status"] == "done"
    assert "DONE.md" in prompts[0] and "Other attempts already chose" not in prompts[0]
    assert "Pitch 1: idea number 1" in prompts[1] and "Pitch 2: idea number 2" in prompts[2]   # told what was taken
    assert [m["score"] for m in job["made"]] == [0.25, 1.0, 0.25]
    best = job["made"][1]
    assert job["best"] == 2 and best["rounds"][0]["kept"] and not best["rounds"][1]["kept"]
    assert "scored 0.6" in prompts[3]                 # the checker's findings went back to the worker
    final = studio.studio_dir(tmp_path) / job["id"] / "final"
    assert (final / "game.txt").read_text() == "round 4"   # round 5 measured worse and was undone
    saved = studio.load(tmp_path, job["id"])
    assert saved["stage"] == "done" and saved["rounds_done"] == 2
    assert "attempt 2: playable 1.00" in studio.summary(saved) and "<- best" in studio.summary(saved)


def test_a_booking_that_runs_out_saves_and_the_next_one_carries_on(tmp_path):
    clock = [1000.0]

    def script(prompt, folder, n):
        (folder / "DONE.md").write_text(f"pitch {n}\n")
        (folder / "score.txt").write_text("0.5")
        clock[0] += 20 * 60                        # each attempt takes 20 minutes
    job = _job(tmp_path, candidates=3, minutes=20, rounds=1)
    assert studio.minutes_left(job) == 3 * 20 + 20
    r = studio.run(tmp_path, job, lambda: FakeHarness(tmp_path, script), 45, measure_fn=score_file, now=lambda: clock[0])
    assert r["status"] == "needs_time" and len(job["made"]) == 2    # 45 min: two attempts, not half of a third
    job2 = studio.load(tmp_path, job["id"])
    assert len(job2["made"]) == 2 and r["minutes_left"] == 20 + 20
    r2 = studio.run(tmp_path, job2, lambda: FakeHarness(tmp_path, script), 120, measure_fn=score_file, now=lambda: clock[0])
    assert r2["status"] == "done" and [m["n"] for m in job2["made"]] == [1, 2, 3]


def test_stop_ends_the_run_and_a_stopped_attempt_is_made_again_later(tmp_path):
    stop = threading.Event()

    def script(prompt, folder, n):
        (folder / "DONE.md").write_text("pitch\n")
        (folder / "score.txt").write_text("1.0")
        if n == 2:
            stop.set()
    job = _job(tmp_path, candidates=3, minutes=5, rounds=0)
    r = studio.run(tmp_path, job, lambda: FakeHarness(tmp_path, script), 120, measure_fn=score_file, cancel=stop)
    assert r["status"] == "stopped" and len(job["made"]) == 1


def test_a_job_without_a_kit_is_measured_by_its_own_check_command(tmp_path):
    folder = tmp_path / "a"
    folder.mkdir()
    (folder / "t.py").write_text("print('3 passed, 1 failed')\nraise SystemExit(1)\n")
    m = studio.measure({"kit": None, "check": f'"{sys.executable}" t.py'}, folder)
    assert m["score"] == 0.75 and m["verdict"] == "broken" and "3 passed" in m["findings"][0]
    (folder / "t.py").write_text("print('ok')\n")
    assert studio.measure({"kit": None, "check": f'"{sys.executable}" t.py'}, folder)["score"] == 1.0
    assert studio.measure({"kit": None, "check": ""}, folder)["verdict"] == "unverified"
    assert studio.measure({"kit": "side"}, folder) == {"score": 0.0, "verdict": "missing", "findings": ["game/index.html was not made"]}


def test_a_kit_attempt_gets_the_kit_and_the_note(tmp_path):
    seen = {}

    def script(prompt, folder, n):
        seen["prompt"], seen["kit"] = prompt, (folder / "kit" / "core.js").is_file()
    job = _job(tmp_path, "Make a polished 2D side-scrolling action game", candidates=1, minutes=5, rounds=0)
    studio.run(tmp_path, job, lambda: FakeHarness(tmp_path, script), 30, measure_fn=score_file)
    assert seen["kit"] and "README.md" in seen["prompt"] and "do not change anything in kit" in seen["prompt"]
    assert "draws NO art" in seen["prompt"] and "window.__game.errors" in seen["prompt"]
    folder = studio.studio_dir(tmp_path) / job["id"] / "attempt-1"
    assert (folder / "game" / "content" / "art.js").is_file()                              # the starter, ready to run
    assert '"../kit/core.js"' in (folder / "game" / "index.html").read_text(encoding="utf-8")


def test_content_copied_from_an_example_or_left_as_the_starter_is_flagged(tmp_path):
    kits = studio.KITS / "side"
    folder = tmp_path / "a"
    studio.setup_kit("side", folder)
    content = folder / "game" / "content"
    found = studio.copied("side", folder)
    assert sorted(f.split(" ")[0] for f in found) == ["game/content/config.js", "game/content/levels.js"]   # (the starter's empty art is not a copy)
    assert all("starter" in f for f in found)
    (content / "config.js").write_text('"use strict";\nForge.content.config = { title: "MINE" };\n', encoding="utf-8")
    import shutil
    shutil.copy(kits / "examples" / "tinydemo" / "game" / "content" / "art.js", content / "art.js")
    (content / "levels.js").write_text('"use strict";\nForge.content.levels = [ /* my own */ ];\n', encoding="utf-8")
    found = studio.copied("side", folder)
    assert len(found) == 1 and "art.js" in found[0] and "tinydemo" in found[0]
    (content / "art.js").write_text('"use strict";\nForge.content.art = { player: function (ctx, p) { ctx.fillRect(p.x, p.y, 4, 4); } };\n', encoding="utf-8")
    assert studio.copied("side", folder) == []


def test_a_game_that_plays_but_has_copied_content_is_not_called_playable(tmp_path, monkeypatch):
    from jevh import playbot
    folder = tmp_path / "a"
    studio.setup_kit("side", folder)
    monkeypatch.setattr(playbot, "run", lambda *a, **k: {"verdict": "playable", "failed": [], "unknown": []})
    m = studio.measure({"kit": "side"}, folder)
    assert m["verdict"] == "unverified" and any("levels.js" in f for f in m["findings"])


def test_the_free_slot_steps_around_tasks_and_other_bookings(tmp_path):
    cal = Calendar(tmp_path / "calendar.db")
    now = datetime(2026, 12, 20, 10, 0).timestamp()
    cal.add("standup", "say hi", on="2026-12-20", at="11:00", now=now)
    s = studio.free_slot(cal, 60, now)
    assert datetime.fromtimestamp(s) >= datetime(2026, 12, 20, 11, 30)    # 10:05 + 60 min would run into 11:00 (-30 min gap)
    job = _job(tmp_path)
    ev = studio.book(cal, job, s, 90)
    assert ev["prompt"] == f"/studio run {job['id']} --minutes 90" and ev["name"].startswith("Studio: ")
    s2 = studio.free_slot(cal, 30, now)
    assert s2 >= s + 90 * 60 or s2 + 30 * 60 <= s - 30 * 60             # never inside the first booking
    assert "about 90 minutes" in studio.ask_text(job, s, 90) and "Book it?" in studio.ask_text(job, s, 90)


def test_the_calendar_runs_a_booking_and_books_the_rest(tmp_path, monkeypatch):
    def script(prompt, folder, n):
        (folder / "DONE.md").write_text("pitch\n")
        (folder / "score.txt").write_text("1.0")
    job = _job(tmp_path, candidates=2, minutes=5, rounds=0)
    monkeypatch.setattr(studio, "measure", score_file)
    real_run = studio.run
    calls = []      # the first booking is cut to 2 minutes; the follow-up gets what it booked
    monkeypatch.setattr(studio, "run", lambda ws, j, mk, minutes, **k: calls.append(1) or real_run(ws, j, mk, 2 if len(calls) == 1 else minutes, **k))
    cal = Calendar(tmp_path / "calendar.db")
    ev = {"prompt": f"/studio run {job['id']} --minutes 10", "persona": ""}
    out = run_event(ev, lambda on_event: FakeHarness(tmp_path, script), threading.Event(), 60)
    assert out["status"] == "ok" and "Work is left" in out["answer"]        # 2 minutes: not even half an attempt (5)
    follow = [e for e in cal.events() if e["prompt"].startswith(f"/studio run {job['id']}")]
    assert len(follow) == 1
    out2 = run_event({"prompt": follow[0]["prompt"]}, lambda on_event: FakeHarness(tmp_path, script), threading.Event(), 60)
    assert out2["status"] == "ok" and "(done)" in out2["answer"]
    assert studio.from_calendar("tidy my inbox", tmp_path, lambda: None) is None
    bad = run_event({"prompt": "/studio run nosuchjob --minutes 5"}, lambda on_event: FakeHarness(tmp_path, script), threading.Event(), 60)
    assert bad["status"] == "error" and "nosuchjob" in bad["error"]


@pytest.mark.skipif(os.environ.get("STUDIO_FULL") != "1", reason="STUDIO_FULL=1: plays the kit demo with the real player bot (~2 min)")
def test_the_kit_demo_measures_playable(tmp_path):
    pytest.importorskip("playwright")
    folder = tmp_path / "a"
    studio.setup_kit("side", folder)
    import shutil
    shutil.rmtree(folder / "game")                     # (the starter: this test plays the finished demo instead)
    shutil.copytree(folder / "kit" / "examples" / "tinydemo" / "game", folder / "game")
    html = folder / "game" / "index.html"
    html.write_text(html.read_text(encoding="utf-8").replace('src="../../../', 'src="../kit/').replace('href="../../../', 'href="../kit/'), encoding="utf-8")
    from jevh import playbot
    r = playbot.run(folder, "side", log=lambda s: None)
    assert r["verdict"] == "playable", r                # (studio.measure would say unverified: the demo's content is a copy)


def test_the_critic_weighs_a_playable_build_by_its_looks_and_its_fixes_go_back():
    m = {"score": 1.0, "verdict": "playable", "findings": []}
    plain = studio.with_critic(m, {"ok": True, "overall": 2, "fixes": ["draw a real hero"]})
    pretty = studio.with_critic(m, {"ok": True, "overall": 8, "fixes": []})
    assert plain["score"] < pretty["score"] <= 1.0 and plain["score"] == 0.52
    assert any("draw a real hero" in f for f in plain["findings"])
    broken = studio.with_critic({"score": 0.25, "verdict": "broken", "findings": ["x"]}, {"ok": True, "overall": 9, "fixes": []})
    assert broken["score"] == 0.25                                     # looks never rescue a broken game
    unrated = studio.with_critic(m, {"ok": False, "fixes": []})        # a critic that failed: a middling build, not a free 1.0
    assert unrated["score"] == 0.7 and plain["score"] < unrated["score"] < pretty["score"]


def test_critique_reads_the_models_json_and_drops_nonsense(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    seen = {}

    class LLM:
        def chat(self, messages):
            seen["content"] = messages[0]["content"]
            return SimpleNamespace(text='ok: {"identity": 3, "art": 2, "readability": 6, "coherence": 4, "polish": 12, "overall": 3, '
                                        '"fixes": ["a", "b", "c", "d"]}')
    c = studio.critique(LLM(), "Make a game", "MAINSPRING", [("title screen", img)])
    assert c["ok"] and c["overall"] == 3 and "polish" not in c and c["fixes"] == ["a", "b", "c"]
    assert any(p.get("type") == "image_url" for p in seen["content"]) and "MAINSPRING" in seen["content"][0]["text"]
    assert not studio.critique(SimpleNamespace(chat=lambda m: SimpleNamespace(text="no idea")), "r", "", [])["ok"]


def test_the_studio_keeps_the_better_looking_of_two_playable_attempts(tmp_path):
    def script(prompt, folder, n):
        (folder / "DONE.md").write_text(f"pitch {n}\n")
        (folder / "score.txt").write_text("1.0")
        (folder / "looks.txt").write_text({1: "3", 2: "8", 3: "5"}[n])
    job = _job(tmp_path, candidates=3, minutes=5, rounds=0)
    critic = lambda j, f: {"ok": True, "overall": float((f / "looks.txt").read_text()), "fixes": []}
    studio.run(tmp_path, job, lambda: FakeHarness(tmp_path, script), 60, measure_fn=score_file, critic=critic)
    assert job["best"] == 2 and "looks 8/10" in studio.summary(job)


@pytest.mark.skipif(os.environ.get("STUDIO_FULL") != "1", reason="STUDIO_FULL=1: screenshots the kit demo for the critic")
def test_critic_shots_capture_the_title_play_a_later_level_and_the_boss(tmp_path):
    folder = studio.KITS / "side" / "examples" / "tinydemo"
    shots = studio.critic_shots(folder, tmp_path / "shots", "side")
    assert [l for l, _ in shots] == ["title screen", "early play", "a later level", "the boss"]


def test_errors_finding_lists_every_error_and_the_kit_note_orders_the_work():
    errs = [f"art.piece{i} is missing: the kit has no default art, draw it in content/art.js" for i in range(20)]
    f = studio.bot_findings({"failed": ["errors"], "errors": {"pass": False, "page": [], "game": errs + errs[:3]}})
    assert len(f) == 1 and all(f"art.piece{i} is" in f[0] for i in range(20)) and f[0].count("piece0 ") == 1
    note = studio.kit_note("side-scroller", Path("/x"))
    assert "first few minutes" in note and "do not read the kit's .js" in note


def test_an_attempt_that_ends_broken_goes_back_to_its_newest_snapshot_that_works(tmp_path):
    folder = tmp_path / "attempt-1"
    (folder / "kit").mkdir(parents=True)
    (folder / "kit" / "engine.js").write_text("kit")
    (folder / "game.js").write_text("good 1")
    studio.snapshot(folder)
    (folder / "game.js").write_text("good 2")
    studio.snapshot(folder)
    (folder / "game.js").write_text("broken")
    (folder / "junk.txt").write_text("x")
    assert not (studio.snaps_dir(folder) / "1" / "kit").exists()

    def measure(job, f):
        ok = (f / "game.js").read_text().startswith("good")
        return {"score": 1.0 if ok else 0.25, "verdict": "playable" if ok else "broken", "findings": []}
    m, snap = studio.rescue({}, folder, measure({}, folder), measure)
    assert snap == "2" and m["verdict"] == "playable" and (folder / "game.js").read_text() == "good 2"
    assert not (folder / "junk.txt").exists() and (folder / "kit" / "engine.js").read_text() == "kit"
    (folder / "game.js").write_text("broken again")                 # every snapshot broken too: left as the worker left it
    for d in studio.snaps_dir(folder).iterdir():
        (d / "game.js").write_text("broken")
    m, snap = studio.rescue({}, folder, measure({}, folder), measure)
    assert snap == "" and (folder / "game.js").read_text() == "broken again"
    m, snap = studio.rescue({}, folder, {"score": 1.0, "verdict": "playable", "findings": []}, measure)
    assert snap == ""                                                # a working attempt is never touched
