"""The teams bench (evals/bench/teams.py): its scorers, validated offline against reference solutions. No model is called."""
import importlib.util
import json
import os
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FULL = os.environ.get("TEAMS_BENCH_FULL") == "1"      # (the heavier browser runs, and the _b variants of the browser tasks: on request, to keep the default run quick)
BENCH = ROOT / "evals" / "bench"
CASES = BENCH / "teams_cases"


@pytest.fixture(scope="module")
def tb():
    spec = importlib.util.spec_from_file_location("teams_bench_under_test", BENCH / "teams.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _score(tb, name, project, tmp_path):
    t = tb.TASKS[name]
    return t["score"](t, project, tmp_path / "no-sessions")


def _project(tb, name, tmp_path):
    p = tmp_path / "project"
    tb.setup_project(name, p)
    return p


@pytest.mark.parametrize("name,pkg", [("cli_app", "inventory"), ("cli_app_b", "todo")])
def test_cli_reference_scores_one(tb, tmp_path, name, pkg):
    p = _project(tb, name, tmp_path)
    shutil.copytree(CASES / name / "ref" / pkg, p / pkg, ignore=shutil.ignore_patterns("__pycache__"))
    r = _score(tb, name, p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]


@pytest.mark.parametrize("name,pkg", [("cli_app", "inventory"), ("cli_app_b", "todo")])
def test_cli_empty_and_stub_score_near_zero(tb, tmp_path, name, pkg):
    p = _project(tb, name, tmp_path)
    assert _score(tb, name, p, tmp_path) == {"gate": False, "score": 0.0, "detail": f"the entry point {pkg}/cli.py was not made"}
    (p / pkg).mkdir()
    for f in ("__init__", "parser", "store", "report", "cli"):
        (p / pkg / f"{f}.py").write_text("raise ImportError('not written yet')\n")
    r = _score(tb, name, p, tmp_path)
    assert r["gate"] and r["score"] < 0.1, r["detail"]


def test_cli_partial_scores_partially(tb, tmp_path):
    p = _project(tb, "cli_app", tmp_path)
    shutil.copytree(CASES / "cli_app" / "ref" / "inventory", p / "inventory", ignore=shutil.ignore_patterns("__pycache__"))
    (p / "inventory" / "report.py").write_text("raise ImportError\n")       # report and the CLI's report/list paths fall
    r = _score(tb, "cli_app", p, tmp_path)
    assert 0.3 < r["score"] < 0.95, r


def test_cli_hidden_test_counts_are_right(tb, tmp_path):
    for name, pkg in (("cli_app", "inventory"), ("cli_app_b", "todo")):
        p = tmp_path / name
        shutil.copytree(CASES / name / "ref" / pkg, p / pkg, ignore=shutil.ignore_patterns("__pycache__"))
        r = tb.run_hidden(name, p, 0)
        assert not r["failed"] and len(r["passed"]) == tb.TASKS[name]["tests"]


@pytest.mark.parametrize("name,ref,bugged", [("seeded_bugs", "shoplib_ref.py", "shoplib_bugged.py"),
                                              ("seeded_bugs_b", "datekit_ref.py", "datekit_bugged.py")])
def test_seeded_bugs_scoring(tb, tmp_path, name, ref, bugged):
    t = tb.TASKS[name]
    p = _project(tb, name, tmp_path)                  # (the bugged module, as the run starts)
    as_given = tb.run_hidden(name, p, t["tests"])
    assert [n for n in as_given["passed"] if n.startswith("test_bug")] == [], "a bug test passes on the bugged module"
    assert len([n for n in as_given["failed"] if n.startswith("test_bug")]) == t["bugs"]
    assert [n for n in as_given["failed"] if n.startswith("test_reg")] == [], "a regression test fails on the bugged module"
    assert len(as_given["passed"]) + len(as_given["failed"]) == t["tests"]
    assert _score(tb, name, p, tmp_path)["score"] == 0.0
    shutil.copy(CASES / name / ref, p / t["marker"])  # (the fixed module)
    r = _score(tb, name, p, tmp_path)
    assert r["score"] == 1.0 and r["bugs_fixed"] == t["bugs"] and not r["regressions"], r


def test_seeded_bugs_only_five_places_differ(tb):
    import difflib
    for ref, bugged in (("seeded_bugs/shoplib_ref.py", "seeded_bugs/shoplib_bugged.py"), ("seeded_bugs_b/datekit_ref.py", "seeded_bugs_b/datekit_bugged.py")):
        a = (CASES / ref).read_text().splitlines()
        b = (CASES / bugged).read_text().splitlines()
        hunks = [op for op in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op[0] != "equal"]
        assert 5 <= len(hunks) <= 6, hunks   # (one bug is a signature line and the line that uses it)


def test_seeded_bugs_penalty_for_breaking_something(tb, tmp_path):
    p = _project(tb, "seeded_bugs", tmp_path)
    src = (CASES / "seeded_bugs" / "shoplib_ref.py").read_text().replace("return max(1, math.ceil(total / per_page))", "return 1")
    (p / "shoplib.py").write_text(src)
    r = _score(tb, "seeded_bugs", p, tmp_path)
    assert r["bugs_fixed"] == 5 and r["regressions"] and r["score"] == pytest.approx(1 - 0.2 * len(r["regressions"]))


@pytest.mark.parametrize("name,data", [("chain_control", "orders.csv"), ("chain_control_b", "readings.csv")])
def test_chain_scoring(tb, tmp_path, name, data):
    gen = tb._load("g_" + name, CASES / name / "gen.py")
    want = gen.solve(CASES / name / data)
    p = _project(tb, name, tmp_path)
    assert (p / data).read_bytes() == (CASES / name / data).read_bytes()
    assert _score(tb, name, p, tmp_path)["gate"] is False
    (p / "result.txt").write_text(f"{want}\n")
    assert _score(tb, name, p, tmp_path)["score"] == 1.0
    (p / "result.txt").write_text(f"{want + 1}\n")
    assert _score(tb, name, p, tmp_path)["score"] == 0.0
    (p / "result.txt").write_text("no idea\n")
    assert _score(tb, name, p, tmp_path)["score"] == 0.0


def test_chain_seeded_data_is_reproducible_and_answers_pinned():
    for name, data, ans in (("chain_control", "orders.csv", 12968.75), ("chain_control_b", "readings.csv", 22.221)):
        gen = importlib.util.spec_from_file_location("g_" + name, CASES / name / "gen.py")
        mod = importlib.util.module_from_spec(gen)
        gen.loader.exec_module(mod)
        import csv
        with open(CASES / name / data, newline="", encoding="utf-8") as f:
            saved = list(csv.reader(f))
        assert saved[0] == mod.FIELDS and saved[1:] == mod.generate(), "the committed CSV is not what the generator makes"
        assert mod.solve(CASES / name / data) == ans


def test_chain_steps_matter():
    """Skipping any one step must change the answer (so no step is decoration): checked on step 3 and step 8 of the orders chain."""
    gen = importlib.util.spec_from_file_location("g_chain", CASES / "chain_control" / "gen.py")
    mod = importlib.util.module_from_spec(gen)
    gen.loader.exec_module(mod)
    src = (CASES / "chain_control" / "gen.py").read_text()
    for old, new in (("rows = [r for i, r in enumerate(ok) if last[r[\"order_id\"]] == i]", "rows = ok"),
                     ("r[\"total\"] *= 0.9", "pass"), ("> 500]", "> 0]")):
        assert old in src
        ns = {"__name__": "g", "__file__": str(CASES / "chain_control" / "gen.py")}
        exec(compile(src.replace(old, new).replace("if __name__", "if False and __name__"), "g", "exec"), ns)
        assert ns["solve"](CASES / "chain_control" / "orders.csv") != mod.solve(CASES / "chain_control" / "orders.csv"), old


def _browser(tb):
    return tb.have_browser() == ""


@pytest.mark.parametrize("name,page", [("browser_game", "breakout.html"), pytest.param("browser_game_b", "snake.html", marks=pytest.mark.skipif(os.environ.get("TEAMS_BENCH_FULL") != "1", reason="TEAMS_BENCH_FULL=1"))])
@pytest.mark.slow
def test_game_reference_scores_one_and_broken_scores_zero(tb, tmp_path, name, page):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, name, tmp_path)
    assert _score(tb, name, p, tmp_path)["gate"] is False                               # nothing made
    shutil.copy(CASES / name / "ref.html", p / page)
    r = _score(tb, name, p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]
    (p / page).write_text("<html><body><script>throw new Error('boom')</script></body></html>")
    r = _score(tb, name, p, tmp_path)
    assert r["gate"] is False and r["score"] == 0.0
    if name == "browser_game":
        (p / page).write_text("<html><body><canvas id='game'></canvas><script>window.__game = {state: 'ready'}</script></body></html>")
        r = _score(tb, name, p, tmp_path)
        assert r["gate"] and r["score"] < 0.2, r["detail"]


def test_game_a_wrong_game_loses_exactly_the_broken_requirements(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, "browser_game", tmp_path)
    html = (CASES / "browser_game" / "ref.html").read_text().replace("g.speed *= 1.1; retarget();", "retarget();")  # no speed-up
    (p / "breakout.html").write_text(html)
    r = _score(tb, "browser_game", p, tmp_path)
    assert r["gate"] and "speed_up" in r["detail"] and 0.9 < r["score"] < 1.0, r["detail"]


def test_locate_falls_back_to_a_session_folder(tb, tmp_path):
    (tmp_path / "project").mkdir()
    s = tmp_path / "sessions" / "s1" / "work" / "inventory"
    s.mkdir(parents=True)
    (s / "cli.py").write_text("x")
    assert tb.locate(tmp_path / "project", tmp_path / "sessions", "inventory/cli.py") == tmp_path / "sessions" / "s1" / "work"
    assert tb.locate(tmp_path / "project", tmp_path / "sessions", "nothing/here.py") is None


def test_every_task_and_arm_builds_a_valid_blueprint(tb, tmp_path):
    from jevh import blueprint
    bps = blueprint.Blueprints(tmp_path / "bp.db", {"timeout_minutes": 1, "max_blueprints": 200})
    for name in tb.TASKS:
        for arm in tb.ARMS:
            if arm == "owner" and "owner_team" not in tb.TASKS[name]:
                continue   # (the owner arm is the open set's)
            nodes, edges, opts = tb.build_arm(name, "pipeline" if arm == "pipeline_read" else arm)
            bp = bps.save(f"{name} {arm}", nodes, edges, options=opts)
            if arm == "owner":
                assert [n["title"] for n in bp["nodes"]] == ["Builder", "Playtester", "Release", "Finisher"]
                assert bp["nodes"][0]["weight"] == 5 and len(bp["edges"]) == 4
                continue
            if arm == "single":
                assert len(bp["nodes"]) == 1 and bp["options"] == {"check": False}
            elif arm == "lead":
                assert [n["id"] for n in bp["nodes"] if n.get("lead")] == ["lead"] and len(bp["nodes"]) == len(tb.workers_of(name)) + 1
                assert all(e["to"] == "lead" for e in bp["edges"])
            else:
                assert len(bp["nodes"]) == len(tb.workers_of(name)) and bp["options"] == {}
        req = tb.request_for(name, tmp_path / "p")
        assert str(tmp_path / "p") in req and "{folder}" not in req
    bps.close()


def test_the_request_never_names_hidden_tests_or_real_folders(tb, tmp_path):
    for name in tb.TASKS:
        req = tb.request_for(name, Path("/work/project"))
        for word in ("hidden", "teams_cases", "pytest cases will", "jev-harness", "Jedidiah"):
            assert word not in req
        assert "Work only inside that project folder" in req


def test_cli_parses_args(tb):
    a = tb.parse_args(["--tasks", "cli_app,browser_game", "--arms", "single,pipeline,lead", "--repeat", "2", "--minutes", "15",
                       "--holdout", "--no-preflight", "--offline"])
    assert (a.tasks, a.arms, a.repeat, a.minutes, a.holdout, a.no_preflight, a.offline) == ("cli_app,browser_game", "single,pipeline,lead", 2, 15.0, True, True, True)
    assert tb.pick_tasks("cli_app,browser_game", True) == ["cli_app_b", "browser_game_b"]
    assert tb.pick_tasks("", False, "core") == ["cli_app", "browser_game", "seeded_bugs", "chain_control"]
    assert tb.pick_tasks("", False, "hard") == ["big_app", "fanout_facts", "cross_bugs", "contradictions"] and len(tb.pick_tasks("", True, "all")) == 12
    assert tb.pick_tasks("", False) == ["game_build", "site_build"] and tb.pick_tasks("", True) == ["game_build_b", "site_build_b"]
    with pytest.raises(SystemExit):
        tb.pick_tasks("nope", False)
    with pytest.raises(SystemExit):
        tb.main(["--arms", "single,bogus", "--no-preflight"])


def test_offline_resweep_of_a_saved_raw_file(tb, tmp_path, capsys):
    rows = []
    for task, single in (("cli_app", 0.5), ("chain_control", 1.0)):
        for arm, s in (("single", single), ("pipeline", single + 0.2), ("pipeline_read", single), ("lead", single - 0.1)):
            for rep in range(2):
                rows.append({"stage": "teams", "task": task, "split": "main", "arm": arm, "rep": rep, "seconds": 600.0 + rep, "status": "ok",
                             "error": "", "timed_out": arm == "lead", "score": min(1.0, s), "gate": True, "detail": "x", "pass": s >= 0.999,
                             "turns": 4, "calls": 90, "output_tokens": 12000, "check": None, "redo": 0})
    out = tmp_path / "bench"
    out.mkdir()
    (out / "teams_raw.json").write_text(json.dumps({"rows": rows, "repeat": 2, "holdout": False, "minutes": 15, "skipped": {"browser_game": "no chromium"}}))
    assert tb.main(["--offline", "--out", str(tmp_path)]) == 0
    text = capsys.readouterr().out
    assert "cli_app" in text and "baseline: single 0.50 -> in the 0.3-0.7 band" in text
    assert "chain_control   (CONTROL" in text and "TOO EASY" in text
    assert "pipeline vs single: +0.20" in text and "checker: run-the-work" in text and "skipped browser_game" in text
    assert "2 timed out" in text
    assert tb.main(["--offline", "--out", str(tmp_path / "empty")]) == 2


def test_live_run_writes_beside_not_over_the_committed_results(tb, tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "evals"))
    import _out
    o = _out.Out(tmp_path)
    assert o.write(tb.RAW) == tmp_path / "bench" / "teams_raw.json"
    assert not tb.RAW.exists() or tb.RAW.read_text()    # (nothing was written to the committed path)


def test_run_arm_plumbing_with_a_scripted_harness(tb, tmp_path, monkeypatch):
    """run_arm end to end with a stand-in harness that writes the right answer (no model): the row has what the summary reads."""
    from types import SimpleNamespace
    gen = tb._load("g_plumb", CASES / "chain_control" / "gen.py")
    want = gen.solve(CASES / "chain_control" / "orders.csv")
    seen = []

    class Scripted:
        session = "scripted"

        def __init__(self, cfg, on_event=None):
            self.cfg, self.session_dir = cfg, tmp_path

        def turn(self, prompt, force=None, model=None):
            seen.append(prompt)
            if "Steps 7-12" in prompt or "Do the whole request" in prompt:
                (self.cfg.workspace / "project" / "result.txt").write_text(f"{want}\n")
            return SimpleNamespace(answer="done", tasks=[], cancelled=False, usage={"total": {"calls": 3, "output": 100}})

        def cancel(self):
            pass

        def close(self):
            pass
    monkeypatch.setattr(tb, "Harness", Scripted)
    cfg = SimpleNamespace(workspace=tmp_path / "ws")
    for arm in ("single", "pipeline", "pipeline_read"):
        r = tb.run_arm(cfg, "chain_control", arm, 1)
        assert r["score"] == 1.0 and r["pass"] and r["gate"] and r["status"] == "ok" and not r["timed_out"], r
        assert r["turns"] >= 1 and r["calls"] == 3 * r["turns"] and r["output_tokens"] == 100 * r["turns"]
    assert all(str(tmp_path) in p or "project" in p for p in seen[:1]) and all("Work only inside that project folder" in p for p in seen)
    text = tb.summarize([r], 1, False, 1)
    assert "chain_control" in text and "pipeline_read" in text


# ---------------------------------------------------------------- the hard set
@pytest.mark.parametrize("name,pkg", [("big_app", "library"), ("big_app_b", "rentals")])
def test_big_app_reference_scores_one_stub_scores_zero(tb, tmp_path, name, pkg):
    p = _project(tb, name, tmp_path)
    assert _score(tb, name, p, tmp_path)["gate"] is False
    if name == "big_app":              # (the stub case once: each scoring is a pytest subprocess)
        (p / pkg).mkdir()
        for f in ("__init__", "validation", "models", "pricing", "storage", "search", "csvio", "reports", "cli"):
            (p / pkg / f"{f}.py").write_text("raise ImportError('not written')\n")
        r = _score(tb, name, p, tmp_path)
        assert r["gate"] and r["score"] < 0.05, r["detail"]
        shutil.rmtree(p / pkg)
    shutil.copytree(CASES / name / "ref" / pkg, p / pkg, ignore=shutil.ignore_patterns("__pycache__"))
    r = tb.run_hidden(name, p, 0)
    assert not r["failed"] and len(r["passed"]) == tb.TASKS[name]["tests"]


def test_big_app_partial_credit(tb, tmp_path):
    p = _project(tb, "big_app", tmp_path)
    shutil.copytree(CASES / "big_app" / "ref" / "library", p / "library", ignore=shutil.ignore_patterns("__pycache__"))
    (p / "library" / "csvio.py").write_text("raise ImportError\n")
    (p / "library" / "reports.py").write_text("raise ImportError\n")
    r = _score(tb, "big_app", p, tmp_path)
    assert 0.6 < r["score"] < 0.95, r


@pytest.mark.parametrize("name,pkg", [("cross_bugs", "metrics"), ("cross_bugs_b", "shipping")])
def test_cross_bugs_scoring(tb, tmp_path, name, pkg):
    t = tb.TASKS[name]
    p = _project(tb, name, tmp_path)                   # (the bugged package, as the run starts)
    as_given = tb.run_hidden(name, p, t["tests"])
    assert [n for n in as_given["passed"] if n.startswith("test_bug")] == []
    assert len([n for n in as_given["failed"] if n.startswith("test_bug")]) == t["bugs"]
    assert [n for n in as_given["failed"] if n.startswith("test_reg")] == [], "a regression test fails on the bugged package"
    assert len(as_given["passed"]) + len(as_given["failed"]) == t["tests"]
    assert _score(tb, name, p, tmp_path)["score"] == 0.0
    shutil.rmtree(p / pkg)
    shutil.copytree(CASES / name / f"{pkg}_ref", p / pkg, ignore=shutil.ignore_patterns("__pycache__"))
    r = _score(tb, name, p, tmp_path)
    assert r["score"] == 1.0 and r["bugs_fixed"] == t["bugs"] and not r["regressions"], r


def test_cross_bugs_a_half_fix_scores_half(tb, tmp_path):
    """Fix the 4 local bugs only: 4/8 (the cross-module ones stay)."""
    p = _project(tb, "cross_bugs", tmp_path)
    ref = CASES / "cross_bugs" / "metrics_ref"
    for f in ("aggregate.py", "alerts.py"):
        shutil.copy(ref / f, p / "metrics" / f)
    r = _score(tb, "cross_bugs", p, tmp_path)
    assert r["bugs_fixed"] == 5 and r["regressions"] == [], r      # (5: the key typo lives in alerts.py too)


def test_cross_bugs_the_bugged_copies_are_exactly_the_edits(tb):
    for name, pkg, edits in (("cross_bugs", "metrics", 9), ("cross_bugs_b", "shipping", 6)):
        import difflib
        changed = 0
        for f in (CASES / name / f"{pkg}_ref").glob("*.py"):
            a = f.read_text().splitlines()
            b = (CASES / name / f"{pkg}_bugged" / f.name).read_text().splitlines()
            changed += sum(1 for op in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op[0] != "equal")
        assert changed == edits - (1 if name == "cross_bugs" else 0) or changed == edits, (name, changed)


def test_fanout_facts_generator_and_scoring(tb, tmp_path):
    for flavor, name, total, top, big in (("a", "fanout_facts", 253442, "Brightmoor Holding Group", 35), ("b", "fanout_facts_b", 232914, "Ploughley Systems", 34)):
        gen = tb._load("g_fan_" + flavor, CASES / "fanout_facts" / "gen.py")
        files, qs = gen.build(flavor)
        assert len(files) == 60 and len([n for n in files if n.startswith("correction_")]) == 6 and len(qs) == 18
        words = [len(t.split()) for n, t in files.items() if n.startswith("report_")]
        assert 1400 <= min(words) and max(words) <= 2700 and 1700 <= sum(words) / len(words) <= 2300
        assert [qs[15]["answer"], qs[16]["answer"], qs[17]["answer"]] == [total, top, big]
        names = [q["text"].split(":")[0] for q in qs[:15]]
        assert len(set(names)) == 15
        corrected = {t.split("annual report of ")[1].split("\n")[0] for n, t in files.items() if n.startswith("correction_")}
        assert sum(1 for n in names if n in corrected) == 4                    # (four of the fact questions need a correction notice)
        # near-duplicate company names: some stem is shared by two companies
        stems = [n.split()[0] for n in {t.split(" - ")[1].split("\n")[0] for k, t in files.items() if k.startswith("report_")}]
        assert len(stems) > len(set(stems)) + 10
        p = _project(tb, name, tmp_path / flavor)
        assert len(list((p / "reports").glob("*.txt"))) == 60
        req = tb.request_for(name, p)
        assert all(f"q{n:02d}." in req for n in range(1, 19)) and "{questions}" not in req
        assert _score(tb, name, p, tmp_path)["gate"] is False
        (p / "answers.json").write_text(json.dumps(gen.reference_answer(qs)))
        assert _score(tb, name, p, tmp_path)["score"] == 1.0
        half = gen.reference_answer(qs)
        for k in list(half)[:9]:
            half[k] = "wrong"
        assert _score(tb, name, p, tmp_path)["score"] == 1.0 and gen.score(half, qs)["score"] == 0.5
        (p / "answers.json").write_text("{not json")
        assert _score(tb, name, p, tmp_path)["score"] == 0.0


def test_fanout_facts_answer_matching_is_exact_but_not_fussy():
    gen = importlib.util.spec_from_file_location("g_fan_m", CASES / "fanout_facts" / "gen.py")
    mod = importlib.util.module_from_spec(gen)
    gen.loader.exec_module(mod)
    qs = [{"id": "q01", "answer": 593}, {"id": "q02", "answer": "Leeds"}, {"id": "q03", "answer": 20530}]
    assert mod.score({"q01": "593", "q02": " leeds ", "q03": "20,530"}, qs)["score"] == 1.0
    assert mod.score({"q01": 594, "q02": "Leeds City", "q03": 20530.5}, qs)["score"] == 0.0
    assert mod.score([], qs)["score"] == 0.0


def test_contradictions_generator_and_f1(tb, tmp_path):
    for flavor, name in (("a", "contradictions"), ("b", "contradictions_b")):
        gen = tb._load("g_con_" + flavor, CASES / "contradictions" / "gen.py")
        docs, truth = gen.build(flavor)
        assert len(docs) == 30 and len(truth) == 8 and len({(t["file"], t["field"]) for t in truth}) == 8
        assert sorted({t["field"] for t in truth}) == ["amount", "date", "name", "quantity"]
        assert all(t["others"] for t in truth) and sum("Amendment No. 1" in d for d in docs.values()) >= 1
        p = _project(tb, name, tmp_path / flavor)
        assert len(list((p / "docs").glob("*.txt"))) == 30
        assert _score(tb, name, p, tmp_path)["gate"] is False
        ref = gen.reference_answer(truth)
        (p / "contradictions.json").write_text(json.dumps(ref))
        assert _score(tb, name, p, tmp_path)["score"] == 1.0
        (p / "contradictions.json").write_text("[]")
        r = _score(tb, name, p, tmp_path)
        assert r["gate"] and r["score"] == 0.0
        # 4 right + 4 false alarms: precision .5, recall .5
        wrong = [{"files": ["email_x.txt", "notes_y.txt"], "field": "date"}] * 4
        assert gen.score(ref[:4] + wrong, truth)["f1"] == 0.5
        # the partner may be any document that states the fact correctly; the field must match; either order
        t0 = truth[0]
        assert gen.score([{"files": [t0["others"][-1], t0["file"]], "field": t0["field"]}], truth)["tp"] == 1
        assert gen.score([{"files": [t0["file"], t0["others"][0]], "field": "amount" if t0["field"] != "amount" else "date"}], truth)["tp"] == 0
        assert gen.score(ref + ref, truth)["precision"] == 0.5
        # a near-miss (the amendment document against its contract) is not a planted contradiction
        am = next(n for n, d in docs.items() if "Amendment No. 1" in d)
        assert gen.score([{"files": [am, "contract_" + am.split("_")[1]], "field": "date"}], truth)["tp"] == 0


# ---------------------------------------------------------------- the build set


def _gb():
    return tb_module("game_build")


def tb_module(name):
    spec = importlib.util.spec_from_file_location("tb_" + name, CASES / name / "make_ref.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.slow
def test_game_build_reference_scores_one_and_empty_zero(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, "game_build", tmp_path)
    r = _score(tb, "game_build", p, tmp_path)
    assert r["score"] == 0.0 and r["gate"] is False
    _gb().build(p, "a")
    r = _score(tb, "game_build", p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]


def test_game_build_partial_credit_and_what_each_missing_piece_costs(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    chk = tb._load("gb_check", CASES / "game_build" / "check.py")
    p = tmp_path / "proj"
    _gb().build(p, "a")
    (p / "dist" / "lantern-run.zip").unlink()                              # no release zip: those two checks fail, the others stay
    (p / "store" / "capsule.png").write_bytes((p / "store" / "capsule.png").read_bytes()[:100])
    r = chk.score(p, "a", only={"zip_contents", "zip_runs", "capsule", "store_page", "art_files", "readme"})
    assert sorted(r["passed"]) == ["art_files", "readme", "store_page"] and set(r["failed"]) == {"zip_contents", "zip_runs", "capsule"}, r["failed"]
    art = chk.score(p, "a", only={"sprite_alpha", "art_not_flat"})
    assert art["score"] == 1.0
    from PIL import Image
    Image.new("RGB", (32, 32), (200, 0, 0)).save(p / "art" / "hero.png")     # a flat opaque square is not a sprite
    art = chk.score(p, "a", only={"sprite_alpha", "art_not_flat"})
    assert art["score"] == 0.0, art


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1: three more browser runs")
def test_game_build_a_broken_game_loses_only_what_it_breaks(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    chk = tb._load("gb_check2", CASES / "game_build" / "check.py")
    p = tmp_path / "proj"
    _gb().build(p, "a")
    html = (p / "game" / "index.html").read_text()
    subset = {"contact_damage", "attack", "start_enter", "initial_state", "game_loads", "api"}
    for old, new, lost in (("if (g.invuln <= 0 && ", "if (", {"contact_damage"}), ("g.score += 100;", "g.score += 10;", {"attack"}),
                           ("window.__game = {", "window.__gaem = {", {"game_loads", "api", "start_enter", "initial_state", "contact_damage", "attack"})):
        assert old in html, old
        (p / "game" / "index.html").write_text(html.replace(old, new))
        assert set(chk.score(p, "a", only=subset)["failed"]) == lost, old


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1 to also score the game_build_b reference")
def test_game_build_b_reference_scores_one(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, "game_build_b", tmp_path)
    _gb().build(p, "b")
    r = _score(tb, "game_build_b", p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]
    chk = tb._load("gb_check3", CASES / "game_build" / "check.py")
    assert chk.score(p, "a", only={"move", "pause"})["score"] < 1.0            # (the a keys do not play the b game: the variants differ)


def test_game_build_requests_and_variants_differ(tb, tmp_path):
    a, b = tb.request_for("game_build", tmp_path / "p"), tb.request_for("game_build_b", tmp_path / "p")
    assert "Energy:" in b and "HP: 3" in a and "ArrowRight" in a and "ArrowRight" not in b and "lone repair robot" in b
    assert all(re.search(rf"^\s*{n}\. ", a, re.M) for n in range(5, 29)) and "ComfyUI" not in a and "Pillow" in a
    assert tb.TASKS["game_build"]["lead"][0] == "Director"


@pytest.mark.slow
def test_site_build_reference_scores_one_empty_zero(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, "site_build", tmp_path)
    assert (p / "site" / "prices.json").is_file()                              # (the given file is there from the start)
    r = _score(tb, "site_build", p, tmp_path)
    assert r["gate"] is False and r["score"] <= 0.05, r
    tb._load("sb_make", CASES / "site_build" / "make_ref.py").build(p, "a")
    r = _score(tb, "site_build", p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]


@pytest.mark.slow
def test_site_build_each_flaw_costs_its_check(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    chk = tb._load("sb_check", CASES / "site_build" / "check.py")
    p = tmp_path / "proj"
    tb._load("sb_make2", CASES / "site_build" / "make_ref.py").build(p, "a")
    site = p / "site"
    # a hard-coded pricing table (right today, wrong when prices.json changes)
    d = json.loads((site / "prices.json").read_text())
    rows = "".join(f"<tr><td>{x['name']}</td><td>${x['price']}</td><td>{x['includes']}</td></tr>" for x in d["plans"])
    html = (site / "pricing.html").read_text()
    (site / "pricing.html").write_text(html.replace("<tbody></tbody>", f"<tbody>{rows}</tbody>").replace('<script src="js/pricing.js"></script>', ""))
    r = chk.score(p, "a", only={"pricing_table", "pricing_dynamic"})
    assert r["passed"] == ["pricing_table"] and "pricing_dynamic" in r["failed"], r
    (site / "pricing.html").write_text(html)
    # one page's footer differs, one image has no alt, one link is dead
    f = (site / "about.html").read_text()
    (site / "about.html").write_text(f.replace("&copy; 2026", "&copy; 2025").replace('<h1>', '<img src="img/gone.png" alt="x"><h1>'))
    (site / "gallery.html").write_text((site / "gallery.html").read_text().replace('alt="Photo 2 of the shop"', 'alt=""'))
    r = chk.score(p, "a", only={"footer_identical", "img_alt", "links_resolve", "nav_identical", "page_index"})
    assert set(r["failed"]) == {"footer_identical", "img_alt", "links_resolve"} and set(r["passed"]) == {"nav_identical", "page_index"}, r["failed"]
    # a form that never validates
    (site / "js" / "contact.js").write_text("document.getElementById('contact-form').addEventListener('submit', e => { e.preventDefault(); });")
    r = chk.score(p, "a", only={"form_fields", "form_empty", "form_bad_email", "form_success"})
    assert r["passed"] == ["form_fields"], r
    # a page that scrolls sideways on a phone
    (site / "css" / "style.css").write_text((site / "css" / "style.css").read_text() + "\nmain { min-width: 700px; }\n")
    r = chk.score(p, "a", only={"mobile_index_about_services", "mobile_pricing_gallery_contact"})
    assert r["score"] == 0.0, r


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1 to also score the site_build_b reference")
def test_site_build_b_reference_scores_one(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, "site_build_b", tmp_path)
    tb._load("sb_make3", CASES / "site_build" / "make_ref.py").build(p, "b")
    r = _score(tb, "site_build_b", p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]


def test_site_build_requests_fill_the_business_in(tb, tmp_path):
    a, b = tb.request_for("site_build", tmp_path / "p"), tb.request_for("site_build_b", tmp_path / "p")
    assert "Tidewater Bike Repair" in a and "Harbour Lane Bakery" in b and "{" not in a and "{" not in b
    assert "4 plans" in a and "5 plans" in b and '"$"' in a and '"\u20ac"' in b


def test_build_teams_and_blueprints(tb):
    for name in ("game_build", "site_build"):
        ws = tb.workers_of(name)
        assert [t for t, _ in ws][0] == "Spec" and ws[-1][0] == "Integrator"
    assert len(tb.workers_of("game_build")) == 5 and len(tb.workers_of("site_build")) == 4


def test_build_set_default_minutes(tb, monkeypatch, tmp_path):
    from types import SimpleNamespace
    seen = []

    def fake(cfg, task, arm, minutes, rep=0, parallel=2):
        seen.append((task, minutes))
        return {"stage": "teams", "task": task, "split": "main", "arm": arm, "rep": rep, "seconds": 1.0, "status": "ok", "error": "", "timed_out": False, "score": 1.0,
                "gate": True, "detail": "x", "pass": True, "turns": 1, "calls": 1, "output_tokens": 1, "check": None, "redo": 0}
    monkeypatch.setattr(tb, "run_arm", fake)
    monkeypatch.setattr(tb, "fresh_cfg", lambda c: SimpleNamespace(workspace=tmp_path / "ws" / "w"))
    monkeypatch.setattr(tb, "have_browser", lambda: "")
    base = ["--no-preflight", "--repeat", "1", "--arms", "single", "--out", str(tmp_path / "out")]
    for argv, want in ((base, 30.0), (base + ["--set", "hard", "--tasks", "big_app"], 20.0), (base + ["--minutes", "7", "--tasks", "site_build"], 7.0)):
        seen.clear()
        assert tb.main(argv) == 0
        assert seen and all(m == want for _, m in seen), (argv, seen)
    assert [t for t, _ in seen] == ["site_build"]
    seen.clear()
    tb.main(base)
    assert [t for t, _ in seen] == ["game_build", "site_build"]


# ---------------------------------------------------------------- the frontier set (studio_build, platform_build)
def _mk(name, variant, dest):
    spec = importlib.util.spec_from_file_location("mk_" + name + variant, CASES / name / "make_ref.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build(dest, variant)


def _chk(name):
    spec = importlib.util.spec_from_file_location("chk_" + name, CASES / name / "check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _edit(path, old, new):
    t = Path(path).read_text(encoding="utf-8")
    assert old in t, old
    Path(path).write_text(t.replace(old, new), encoding="utf-8")


def test_frontier_set_registration_and_teams(tb):
    assert tb.pick_tasks("", False, "frontier") == ["studio_build", "platform_build"] and tb.pick_tasks("", True, "frontier") == ["studio_build_b", "platform_build_b"]
    assert tb.pick_tasks("studio_build", True) == ["studio_build_b"] and "frontier" in tb.parse_args(["--set", "frontier"]).which
    assert len(tb.workers_of("studio_build")) == 7 and len(tb.workers_of("platform_build")) == 6
    for name, nodes, edges in (("studio_build", 7, 9 + 0), ("platform_build_b", 6, 8)):
        n, e, o = tb.build_arm(name, "pipeline")
        assert len(n) == nodes and len(e) == edges + (0 if name == "platform_build_b" else 0), (name, len(n), len(e))
        ids = {x["id"] for x in n}
        assert all(x["from"] in ids and x["to"] in ids for x in e)
        assert len(tb.build_arm(name, "single")[0]) == 1 and tb.build_arm(name, "lead")[0][-1]["title"] == "Director"
    # the studio team ends in the release node, fed by the integrator; the platform team ends in its integrator
    n, e, _ = tb.build_arm("studio_build", "pipeline")
    assert {"from": "w5", "to": "w6"} in e and sum(1 for x in e if x["from"] == "w0") == 4
    assert [t for t, _ in tb.workers_of("studio_build")][-2:] == ["Integrator", "QA and Release"] and tb.workers_of("platform_build")[-1][0] == "Integrator"


def test_frontier_default_minutes(tb, monkeypatch, tmp_path):
    from types import SimpleNamespace
    seen = []

    def fake(cfg, task, arm, minutes, rep=0, parallel=2):
        seen.append((task, minutes))
        return {"stage": "teams", "task": task, "split": "main", "arm": arm, "rep": rep, "seconds": 1.0, "status": "ok", "error": "", "timed_out": False, "score": 1.0,
                "gate": True, "detail": "x", "pass": True, "turns": 1, "calls": 1, "output_tokens": 1, "check": None, "redo": 0}
    monkeypatch.setattr(tb, "run_arm", fake)
    monkeypatch.setattr(tb, "fresh_cfg", lambda c: SimpleNamespace(workspace=tmp_path / "ws" / "w"))
    monkeypatch.setattr(tb, "have_browser", lambda: "")
    base = ["--no-preflight", "--repeat", "1", "--arms", "single", "--out", str(tmp_path / "out")]
    assert tb.main(base + ["--set", "frontier"]) == 0
    assert [t for t, _ in seen] == ["studio_build", "platform_build"] and all(m == 45.0 for _, m in seen)
    seen.clear()
    assert tb.main(base + ["--set", "frontier", "--holdout", "--minutes", "9"]) == 0
    assert [t for t, _ in seen] == ["studio_build_b", "platform_build_b"] and all(m == 9.0 for _, m in seen)


def test_studio_request_numbers_variants_and_given_file(tb, tmp_path):
    a, b = tb.request_for("studio_build", tmp_path / "p"), tb.request_for("studio_build_b", tmp_path / "p")
    assert "[[" not in a and "[[" not in b and "Lantern Run" in a and "Rust Orbit" in b and "Energy: 3" in b and "HP: 3" in a
    assert "200 pixels per second" in a and "240 pixels per second" in b and "ArrowRight" in a and "ArrowRight" not in b
    for n in range(1, 34):
        assert re.search(rf"^\s*{n}\. ", a, re.M), f"item {n} of the studio request"
    p = _project(tb, "studio_build", tmp_path)
    assert json.loads((p / "shop.json").read_text())["items"][0]["price"] == 30                       # (the given shop.json is there from the start)
    p2 = tmp_path / "pb"
    tb.setup_project("studio_build_b", p2)
    assert json.loads((p2 / "shop.json").read_text())["items"][0]["price"] == 40


def test_platform_request_numbers_and_variants(tb, tmp_path):
    a, b = tb.request_for("platform_build", tmp_path / "p"), tb.request_for("platform_build_b", tmp_path / "p")
    assert "@" not in a.replace("@media", "") and "@" not in b
    assert "/api/projects" in a and "/api/shelves" in b and "/api/projects" not in b and '"@APP@"' not in a and "Tasklane" in a and "Shelfmark" in b
    for n in range(1, 26):
        assert re.search(rf"^\s*{n}\. ", a, re.M), f"item {n} of the platform request"
    assert "per_page (integer 1 to 50" in a and "1 to 30" in b


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1: the reference game takes ~20 s to score")
def test_studio_reference_scores_one_and_empty_zero(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, "studio_build", tmp_path)
    r = _score(tb, "studio_build", p, tmp_path)
    assert r["score"] <= 0.02 and r["gate"] is False, r["detail"]                 # (only "shop.json is unchanged" holds: the file is given)
    assert r["detail"].startswith("1/87 checks")
    _mk("studio_build", "a", p)
    r = _score(tb, "studio_build", p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]
    assert "87/87" in r["detail"] or "/87 checks" in r["detail"]


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1: the _b reference game")
def test_studio_b_reference_scores_one_and_the_variants_differ(tb, tmp_path):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, "studio_build_b", tmp_path)
    _mk("studio_build", "b", p)
    r = _score(tb, "studio_build_b", p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]
    r = _chk("studio_build").score(p, "a", only={"title_state", "move_clamp", "shop_given", "hud"})
    assert r["score"] < 1.0, r                       # (the a checker does not accept the b game)


STUDIO_BREAKS = {
    # name: (file, old, new, the checks it must cost, and only those)
    "no_editor": ("editor/index.html", None, None, {"editor_loads_empty_export", "editor_tools", "editor_enemies", "editor_objects", "editor_name_width", "editor_erase", "editor_undo",
                                                    "editor_import", "editor_level_plays"}),
    "no_buying": ("game/index.html", "function buy(i) {", "function buy(i) { return;", {"shop_reads_file", "buy_maxhp", "buy_reach", "buy_heal", "buy_poor", "snd_buy"}),
    "no_save": ("game/index.html", "localStorage.setItem(CFG.SAVEKEY", "localStorage.setItem('x' + CFG.SAVEKEY", {"save_written", "continue"}),
    "silent": ("game/index.html", "audio.played.push(name);", "", {"snd_jump", "snd_attack", "snd_coin", "snd_hurt", "snd_shoot", "snd_buy", "snd_mute"}),
    "no_particles": ("game/index.html", "function puff(n) {", "function puff(n) { return;", {"particles_kill", "particles_coin", "particles_cap", "reduced_motion"}),
    "flat_flyer": ("game/index.html", "e.y = e.y0 + CFG.FAMP * Math.sin(2 * Math.PI * g.lvTime / CFG.FPER);", "e.y = e.y0;", {"flyer"}),
    "no_tests": ("tests/run_tests.py", None, None, {"layout", "tests_run", "tests_detect_breakage"}),
    "level_3_without_shooter": ("levels/level_3.json", '"shooter"', '"patrol"', {"level_3_ok"}),
    "chase_speed": ("game/index.html", "Math.min(Math.abs(d), CFG.CSPEED * s)", "Math.min(Math.abs(d), 0.5 * CFG.CSPEED * s)", {"chase_near"}),
    "no_pause": ("game/index.html", "else if (k === 'p') {", "else if (k === 'P') {", {"pause"}),
}


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1: ten broken copies of the reference game")
@pytest.mark.parametrize("flaw", sorted(STUDIO_BREAKS))
def test_studio_a_missing_subsystem_costs_exactly_its_checks(tb, tmp_path, flaw):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    file, old, new, lost = STUDIO_BREAKS[flaw]
    p = _mk("studio_build", "a", tmp_path / "proj")
    if old is None:
        (p / file).unlink()
    else:
        _edit(p / file, old, new)
    chk = _chk("studio_build")
    control = {"hud", "title_state", "patrol", "store_page", "level_types", "attack"}
    r = chk.score(p, "a", only=lost | control | {"zip_runs"})
    assert set(r["failed"]) == lost, (flaw, r["failed"])


def test_studio_check_count_and_names_unique():
    chk = _chk("studio_build")
    names = [n for n, _ in chk.CHECKS]
    assert len(names) == len(set(names)) and 70 <= len(names) <= 95, len(names)


def test_platform_check_count_and_names_unique():
    chk = _chk("platform_build")
    names = [n for n, _ in chk.CHECKS]
    assert len(names) == len(set(names)) and 60 <= len(names) <= 85, len(names)


def test_platform_empty_folder_scores_zero_fast(tb, tmp_path):
    p = _project(tb, "platform_build", tmp_path)
    t0 = __import__("time").time()
    r = _chk("platform_build").score(p, "a", only={"layout", "health", "register_ok", "seed_data", "tests_run", "csv_basic", "rate_limit_block", "session_survives_restart", "concurrent"})
    assert r["score"] == 0.0 and r["gate"] is False and len(r["failed"]) == r["total"], r
    assert __import__("time").time() - t0 < 60


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1: the reference platform takes ~70 s to score")
@pytest.mark.parametrize("variant,name", [("a", "platform_build"), ("b", "platform_build_b")])
def test_platform_reference_scores_one(tb, tmp_path, variant, name):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    p = _project(tb, name, tmp_path)
    _mk("platform_build", variant, p)
    r = _score(tb, name, p, tmp_path)
    assert r["gate"] and r["score"] == 1.0, r["detail"]
    assert "/78 checks" in r["detail"] or "78/78" in r["detail"]


PLATFORM_BREAKS = {
    "unsalted": ("app/server.py", 'salt = secrets.token_hex(16)', 'salt = "00" * 16', {"password_salted"}, {"password_salted", "password_hashed", "login_ok", "register_ok"}),
    "pages_floor": ("app/server.py", '"pages": -(-total // per)', '"pages": total // per', {"page_shape", "page_slice"}, {"page_shape", "page_slice", "page_validation", "page_empty", "parent_create"}),
    "csv_unquoted": ("app/server.py", "w.writerow([r[k] for k in C_FIELDS])", 'buf.write(",".join(str(r[k]) for k in C_FIELDS) + "\\r\\n")', {"csv_quoting"},
                     {"csv_quoting", "csv_basic", "csv_filter_sort_paging", "child_create"}),
    "no_rate_limit": ("app/server.py", "if len(f) >= self.maxn:", "if False:", {"rate_limit_block", "rate_limit_good_logins_free", "rate_limit_window", "rate_limit_defaults"},
                      {"rate_limit_block", "rate_limit_good_logins_free", "rate_limit_window", "rate_limit_defaults", "login_ok", "login_bad"}),
    "no_seed": ("app/seed.py", None, None, {"layout", "seed_data", "seed_idempotent"}, {"layout", "seed_data", "seed_idempotent", "health"}),
    "no_tests": ("tests/test_api.py", None, None, {"layout", "tests_run", "tests_detect_breakage"}, {"layout", "tests_run", "tests_detect_breakage", "health"}),
    "admin_open_to_all": ("app/server.py", 'if u["role"] != "admin":\n            raise Err(403, {"error": "forbidden"})\n        return u', "return u", {"admin_forbidden", "admin_role"},
                          {"admin_forbidden", "admin_role", "admin_list", "me"}),
    "frontend_no_admin_page": ("app/static/admin.html", None, None, {"layout", "ui_admin", "ui_admin_forbidden", "ui_static_pages"}, {"layout", "ui_admin", "ui_admin_forbidden", "ui_static_pages", "ui_login"}),
}


@pytest.mark.skipif(not FULL, reason="TEAMS_BENCH_FULL=1: eight broken copies of the reference platform")
@pytest.mark.parametrize("flaw", sorted(PLATFORM_BREAKS))
def test_platform_a_missing_part_costs_exactly_its_checks(tb, tmp_path, flaw):
    if not _browser(tb):
        pytest.skip("no Playwright/Chromium")
    file, old, new, lost, subset = PLATFORM_BREAKS[flaw]
    p = _mk("platform_build", "a", tmp_path / "proj")
    if old is None:
        (p / file).unlink()
    else:
        _edit(p / file, old, new)
    r = _chk("platform_build").score(p, "a", only=subset)
    assert set(r["failed"]) == lost, (flaw, r["failed"])


def test_a_kit_arm_copies_the_kit_into_the_project_and_its_example_still_loads(tb, tmp_path):
    """single_kit / owner_kit: the kit lands in project/kit with its README, contract, examples and tools, the examples' paths are
    rewritten for the new place, the request says how to use it, and the arm's team is the plain arm's."""
    project = tmp_path / "project"
    tb.setup_project("open_game", project)
    tb.setup_kit("open_game", project)
    kit = project / "kit"
    for f in ("core.js", "engine.js", "actors.js", "boss.js", "game.js", "screens.js", "README.md", "CONTRACT.md", "tools/release.py",
              "examples/tinydemo/game/index.html", "examples/tinydemo/game/content/levels.js"):
        assert (kit / f).is_file(), f
    html = (kit / "examples/tinydemo/game/index.html").read_text(encoding="utf-8")
    assert "../../../kit/" not in html and '"../../../core.js"' in html
    from jevh import studio
    note = studio.kit_note("side-scroller", project)
    assert "README.md" in note and "content" in note and "do not change anything in kit" in note and "draws NO art" in note
    assert (project / "game" / "content" / "art.js").is_file()        # the starter
    assert tb.kit_arm("owner_kit") and tb.kit_arm("single_kit") and not tb.kit_arm("owner")
    assert tb.build_arm("open_game", "owner_kit".removesuffix("_kit")) == tb.build_arm("open_game", "owner")
    other = tmp_path / "other"
    tb.setup_kit("open_game_b", other)                       # the roguelite has the top-down kit
    assert (other / "kit" / "core.js").is_file() and (other / "kit" / "examples" / "tinycrypt" / "game" / "index.html").is_file()
    assert "../../../kit/" not in (other / "kit" / "examples" / "tinycrypt" / "game" / "index.html").read_text(encoding="utf-8")
    assert studio.kit_note("top-down", other).startswith("Build it on the top-down kit")
    assert tb.TASKS["open_game_b"]["kit"] == "topdown"
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto((kit / "examples/tinydemo/game/index.html").as_uri())
            pg.wait_for_timeout(1200)
            state = pg.evaluate("window.__game && window.__game.state")
            b.close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no chromium: {e}")
    assert state == "title" and not errs


def test_the_studio_arm_runs_a_studio_job_and_its_final_becomes_the_project(tb, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from jevh import studio
    seen = []

    class H:
        session = "s"

        def cancel(self):
            pass

        def turn(self, prompt, force=None):
            folder = Path(re.findall(r"(?:Put the project in|The project in) (\S.+?)(?:\.\n| was measured)", prompt)[-1])
            seen.append(prompt)
            (folder / "DONE.md").write_text(f"Game {len(seen)}\n")
            (folder / "game").mkdir(exist_ok=True)
            (folder / "game" / "index.html").write_text(f"<p>{len(seen)}</p>")
            return SimpleNamespace(answer="", cancelled=False)
    monkeypatch.setattr(studio, "measure", lambda job, folder: {"score": 1.0 if "<p>2</p>" in (folder / "game/index.html").read_text() else 0.5,
                                                                "verdict": "playable", "findings": []})
    cfg = SimpleNamespace(workspace=tmp_path / "ws")
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("STUDIO_NO_CRITIC", "1")      # (the critic needs the real model; tests/test_studio.py covers it)
    out = tb._run_studio(cfg, "open_game", project, 10, H)
    assert out["status"] == "ok" and out["studio"]["best"] == 2, out
    assert len(seen) == tb.STUDIO_N + tb.STUDIO_ROUNDS
    assert "{folder}" not in seen[0] and "your folder (named below)" in seen[0] and "kit" in seen[0]
    assert (project / "game" / "index.html").read_text() == "<p>2</p>"   # both fix rounds measured worse: undone
