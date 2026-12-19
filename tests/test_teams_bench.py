"""The teams bench (evals/bench/teams.py): its scorers, validated offline against reference solutions. No model is called."""
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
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


@pytest.mark.parametrize("name,page", [("browser_game", "breakout.html"), ("browser_game_b", "snake.html")])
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
    bps = blueprint.Blueprints(tmp_path / "bp.db", {"timeout_minutes": 1})
    for name in tb.TASKS:
        for arm in tb.ARMS:
            nodes, edges, opts = tb.build_arm(name, "pipeline" if arm == "pipeline_read" else arm)
            bp = bps.save(f"{name} {arm}", nodes, edges, options=opts)
            if arm == "single":
                assert len(bp["nodes"]) == 1 and bp["options"] == {"check": False}
            elif arm == "lead":
                assert [n["id"] for n in bp["nodes"] if n.get("lead")] == ["lead"] and len(bp["nodes"]) == len(tb.TASKS[name]["team"]["workers"]) + 1
                assert all(e["to"] == "lead" for e in bp["edges"])
            else:
                assert len(bp["nodes"]) == len(tb.TASKS[name]["team"]["workers"]) and bp["options"] == {}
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
    assert tb.pick_tasks("", False) == ["cli_app", "browser_game", "seeded_bugs", "chain_control"]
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

        def turn(self, prompt, force=None):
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
