"""Blueprints: the graph is checked before it is saved (ids, wires, blocks that exist, no loop back on itself, even
through blocks), a run is a team at work in one session (each node a turn, pinned to its assistant, seeing what the
nodes wired into it produced), blocks run in the team's session, the queue runs one blueprint at a time and can be
stopped, the dashboard's API saves, runs, stops and removes, and the command line lists and runs. All offline."""
import random
import threading
from pathlib import Path
import time

import pytest

from jevh import blueprint
from jevh.blueprint import Blueprints, BlueprintError, Runner, order, run_blueprint
from jevh.jev import Jev
from jevh.orchestrator import Harness

from conftest import FakeSystemOne, ScriptedLLM, noul_ans, py
from test_web import auth, make_client


TEAM = [
    {"id": "r", "kind": "agent", "persona": "daily_assistant", "title": "Research", "desc": "look it up", "x": 0, "y": 0},
    {"id": "d", "kind": "agent", "persona": "high_end_dev", "title": "Build", "desc": "build it", "x": 220, "y": 0},
]
WIRES = [{"from": "r", "to": "d"}]


@pytest.fixture
def bps(tmp_path):
    b = Blueprints(tmp_path / "blueprint.db")
    yield b
    b.close()


# ---------------------------------------------------------------- the graph

def test_a_team_is_saved_with_its_wires(bps):
    b = bps.save("Ship it", TEAM, WIRES, description="a demo team")
    assert b["id"] and b["name"] == "Ship it" and b["is_block"] is False
    assert [n["id"] for n in b["nodes"]] == ["r", "d"] and b["edges"] == WIRES
    assert order(b["nodes"], b["edges"]) == ["r", "d"]


def test_a_graph_that_loops_back_on_itself_is_refused(bps):
    with pytest.raises(BlueprintError, match="loops back"):
        bps.save("Loop", [{"id": "a"}, {"id": "b"}], [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}])
    # ...and a wire into a node that is not there, or into itself
    with pytest.raises(BlueprintError, match="not on the canvas"):
        bps.save("Dangling", TEAM, [{"from": "r", "to": "zz"}])
    with pytest.raises(BlueprintError, match="itself"):
        bps.save("Self", TEAM, [{"from": "r", "to": "r"}])


def test_a_block_must_exist_and_may_not_end_up_inside_itself(bps):
    with pytest.raises(BlueprintError, match="not saved"):
        bps.save("Bad block", [{"id": "a", "kind": "block", "block": 99}])
    a = bps.save("A", [{"id": "x", "kind": "agent"}], [])
    b = bps.save("B", [{"id": "y", "kind": "agent"}, {"id": "s", "kind": "block", "block": a["id"]}], [])
    with pytest.raises(BlueprintError, match="inside itself"):
        bps.save("A again", [{"id": "x", "kind": "agent"}, {"id": "s", "kind": "block", "block": b["id"]}], [], bid=a["id"])
    with pytest.raises(BlueprintError, match="this very blueprint"):
        bps.save("Self block", [{"id": "s", "kind": "block", "block": a["id"]}], [], bid=a["id"])
    # a blueprint in use as a block is not deleted from under it
    with pytest.raises(BlueprintError, match="uses it as a block"):
        bps.delete(a["id"])


def test_saving_needs_a_name_and_a_node(bps):
    with pytest.raises(BlueprintError, match="name"):
        bps.save("   ", TEAM, WIRES)
    with pytest.raises(BlueprintError, match="at least one node"):
        bps.save("Empty", [])
    with pytest.raises(BlueprintError, match="own id"):
        bps.save("Dupes", [{"id": "a"}, {"id": "a"}])


def test_changing_and_removing(bps):
    b = bps.save("Ship it", TEAM, WIRES)
    b2 = bps.save("Ship it v2", TEAM[:1], [], bid=b["id"], is_block=True)
    assert b2["name"] == "Ship it v2" and b2["is_block"] and b2["nodes"][0]["id"] == "r"
    bps.rename(b["id"], "Ship it v3", is_block=False)
    assert bps.get(b["id"])["name"] == "Ship it v3"
    assert bps.delete(b["id"]) and bps.get(b["id"]) is None
    assert not bps.delete(b["id"])
    with pytest.raises(BlueprintError, match="no blueprint"):
        bps.need(b["id"])


def test_the_revision_goes_up_on_every_change(bps):
    rev0 = bps.rev()
    b = bps.save("x", TEAM, WIRES)
    assert bps.rev() > rev0
    rev1 = bps.rev()
    bps.save("x", TEAM, WIRES, bid=b["id"])
    assert bps.rev() > rev1


def test_a_node_may_pin_the_model_its_turns_run_on(bps):
    m = {"provider": "anthropic", "model": "claude-opus-5", "effort": "high"}
    b = bps.save("Pinned", [{"id": "a", "kind": "agent", "model": m},
                            {"id": "b", "kind": "agent"},
                            {"id": "c", "kind": "agent", "model": {"provider": " p ", "model": " m ",
                                                                    "think": "unlimited", "temperature": 0.3,
                                                                    "max_tokens": 500, "context_length": 8000,
                                                                    "native_tools": True,
                                                                    "extra": {"reasoning_effort": "low"},
                                                                    "fallback": {"provider": "q", "model": "n"},
                                                                    "nonsense": "dropped"}}], [])
    nodes = {n["id"]: n for n in bps.get(b["id"])["nodes"]}
    assert nodes["a"]["model"] == m                       # normalised: unknown keys dropped, the rest kept
    assert nodes["b"]["model"] is None                    # no model: the key is there, null (every read uses .get)
    assert nodes["c"]["model"] == {"provider": "p", "model": "m", "think": "unlimited", "temperature": 0.3,
                                   "max_tokens": 500, "context_length": 8000, "native_tools": True,
                                   "extra": {"reasoning_effort": "low"}, "fallback": {"provider": "q", "model": "n"}}


def test_a_bad_model_block_is_refused(bps):
    bad = ["not-a-dict", {}, {"provider": ""}, {"model": "m"}, {"provider": 5, "model": "m"},
           {"provider": "p", "model": "  "},
           {"provider": "p", "model": "m", "extra": "no"},
           {"provider": "p", "model": "m", "fallback": "no"},
           {"provider": "p", "model": "m", "fallback": {"provider": "q"}}]
    for i, m in enumerate(bad):
        with pytest.raises(BlueprintError, match="model"):
            bps.save(f"Bad {i}", [{"id": "a", "kind": "agent", "model": m}], [])
    # a fallback that carries a fallback of its own: the nesting is dropped, not an error
    b = bps.save("Nested", [{"id": "a", "kind": "agent",
                             "model": {"provider": "p", "model": "m",
                                       "fallback": {"provider": "q", "model": "n",
                                                    "fallback": {"provider": "x", "model": "y"}}}}], [])
    assert bps.get(b["id"])["nodes"][0]["model"]["fallback"] == {"provider": "q", "model": "n"}
    # a block node takes no model (the same rule as leading: only an assistant can)
    with pytest.raises(BlueprintError, match="only an assistant can pin a model"):
        bps.save("BlockModel", [{"id": "a", "kind": "block", "block": 1,
                                 "model": {"provider": "p", "model": "m"}}], [])


# ---------------------------------------------------------------- running a team

class FakeResult:
    def __init__(self, answer):
        self.answer, self.tasks, self.cancelled = answer, [], False


class FakeHarness:
    """Stands in for a Harness: records every turn (prompt, persona) and answers as told. The model
    override each turn was given rides in `models`, parallel to `turns`."""
    session = "fake-session"

    def __init__(self, answers=None):
        self.turns, self.closes, self.models = [], 0, []
        self.answers = answers or []

    def turn(self, prompt, force=None, model=None):
        self.turns.append((prompt, force))
        self.models.append(model)
        return FakeResult(self.answers.pop(0) if self.answers else f"answer by {force or 'routed'}")

    def cancel(self):
        pass

    def close(self):
        self.closes += 1


def test_a_team_runs_in_order_each_seeing_what_the_nodes_wired_into_it_produced(bps):
    b = bps.save("Ship", TEAM, WIRES)
    h = FakeHarness(["research done", "build done"])
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "ok" and out["session"] == "fake-session"
    assert [s["status"] for s in out["nodes"] if s["id"] != "__check__"] == ["ok", "ok"]
    assert [f for _, f in h.turns][:2] == ["daily_assistant", "high_end_dev"]   # each node pinned to its assistant (then the check)
    assert "ship the page" in h.turns[0][0] and "look it up" in h.turns[0][0]
    assert "research done" in h.turns[1][0]                                   # Build sees what Research produced
    assert out["answer"].startswith("[Build]")
    assert h.closes == 1                                                       # the run's harness is closed after the run


def test_a_node_without_an_assistant_is_routed_by_jev(bps):
    b = bps.save("Routed", [{"id": "a", "kind": "agent", "persona": None, "title": "Any"}], [])
    h = FakeHarness()
    out = run_blueprint(b, "do it", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "ok" and h.turns[0][1] is None


def test_a_block_runs_in_the_teams_session_and_hands_its_answer_on(bps):
    block = bps.save("Research block", [{"id": "s", "kind": "agent", "persona": "daily_assistant", "title": "Scout"}], [],
                     is_block=True)
    team = bps.save("Big", [{"id": "b1", "kind": "block", "title": "Research", "block": block["id"]},
                            {"id": "f", "kind": "agent", "persona": "high_end_dev", "title": "Final"}],
                    [{"from": "b1", "to": "f"}])
    h = FakeHarness(["scouted", "finalized"])
    out = run_blueprint(team, "do research", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "ok"
    assert [s["status"] for s in out["nodes"] if s["id"] != "__check__"] == ["ok", "ok"]
    assert out["nodes"][0]["nodes"][0]["answer"] == "scouted"      # the block's own node log rides along
    assert "scouted" in h.turns[1][0]                               # Final sees the block's answer
    assert h.closes == 1                                            # the team's session is closed once, by the run that made it


def test_a_blocks_inner_nodes_carry_their_own_models(bps):
    """A block node itself takes no model; the blueprint it points at keeps working as usual, its own
    nodes' pins riding into their turns through the same harness."""
    inner_model = {"provider": "qwen4-q8-strata-3090", "model": "qwen4-35b-a3b-q8_0"}
    block = bps.save("Research block", [{"id": "s", "kind": "agent", "persona": "daily_assistant",
                                         "title": "Scout", "model": inner_model}], [], is_block=True)
    team = bps.save("Big", [{"id": "b1", "kind": "block", "title": "Research", "block": block["id"]},
                            {"id": "f", "kind": "agent", "persona": "high_end_dev", "title": "Final",
                             "model": {"provider": "anthropic", "model": "claude-opus-5"}}],
                    [{"from": "b1", "to": "f"}])
    h = FakeHarness(["scouted", "finalized"])
    out = run_blueprint(team, "do research", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "ok"
    assert h.models == [inner_model, {"provider": "anthropic", "model": "claude-opus-5"}, None]
    # the block node's own turn (the check) gets no override; the inner node's pin reached the harness


def test_a_failed_node_stops_the_team_and_says_why(bps):
    class Boom(FakeHarness):
        def turn(self, prompt, force=None, model=None):
            self.turns.append((prompt, force))
            if force == "high_end_dev":
                raise RuntimeError("model down")
            return FakeResult("ok so far")
    b = bps.save("Ship", TEAM, WIRES)
    h = Boom()
    out = run_blueprint(b, "ship", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "error" and "model down" in out["error"]
    assert [s["status"] for s in out["nodes"]] == ["ok", "error"]


def test_a_stopped_run_is_cancelled(bps):
    cancel = threading.Event()
    cancel.set()
    b = bps.save("Ship", TEAM, WIRES)
    out = run_blueprint(b, "ship", bps.get, lambda oe: FakeHarness(), cancel, 60)
    assert out["status"] == "cancelled" and all(s["status"] == "cancelled" for s in out["nodes"])


def test_a_broken_blueprint_is_an_error_result_not_a_crash(bps):
    b = bps.save("Ship", TEAM, WIRES)
    def boom(oe):
        raise RuntimeError("no harness for you")
    out = run_blueprint(b, "ship", bps.get, boom, threading.Event(), 60)
    assert out["status"] == "error" and "RuntimeError: no harness" in out["error"]


# ---------------------------------------------------------------- the queue

class Doer:
    def __init__(self, status="ok", wait=None):
        self.status, self.wait, self.did = status, wait, []

    def __call__(self, bp, request, cancel):
        self.did.append((bp["id"], request))
        if self.wait:
            self.wait.wait(5)
        return {"status": self.status, "answer": "done", "error": "", "session": "s", "nodes": []}


def test_the_queue_runs_one_blueprint_at_a_time(bps):
    b = bps.save("Ship", TEAM, WIRES)
    gate = threading.Event()
    doer = Doer(wait=gate)
    runner = Runner(bps, doer)
    runner.start()
    r1 = runner.run_now(b["id"], "first")
    time.sleep(0.3)
    r2 = runner.run_now(b["id"], "second")     # (queued behind the first: the run is recorded, not started)
    running = [r["request"] for r in bps.active(b["id"]) if r["status"] == "running"]
    assert running == ["first"]   # (only one is running; the second is queued behind it)
    gate.set()
    end = time.time() + 10
    while time.time() < end and bps.active(b["id"]):   # (wait for the team to be done, not for the rows to exist)
        time.sleep(0.05)
    runs = bps.runs(b["id"])
    assert [r["status"] for r in sorted(runs, key=lambda r: r["id"])] == ["ok", "ok"]
    assert [d[1] for d in doer.did] == ["first", "second"]
    runner.stop()


def test_stop_ends_the_running_one_and_cancels_the_ones_waiting(bps):
    b = bps.save("Ship", TEAM, WIRES)
    gate = threading.Event()
    doer = Doer(wait=gate)
    runner = Runner(bps, doer)
    runner.start()
    runner.run_now(b["id"], "first")
    time.sleep(0.3)
    runner.run_now(b["id"], "second")
    assert runner.stop_run(b["id"])
    gate.set()
    end = time.time() + 10
    while time.time() < end and bps.active(b["id"]):
        time.sleep(0.05)
    runs = sorted(bps.runs(b["id"]), key=lambda r: r["id"])
    assert runs[0]["request"] == "first" and runs[1]["request"] == "second"
    assert runs[1]["status"] == "cancelled" and "before it started" in runs[1]["error"]
    assert [d[1] for d in doer.did] == ["first"]          # (the waiting one never ran)
    assert not runner.running()
    runner.stop()


def test_runs_a_dead_dashboard_left_are_reaped_not_running_forever(bps, tmp_path):
    b = bps.save("Ship", TEAM, WIRES)
    queued = bps.add_run(b["id"], "left in a queue that died")
    running = bps.add_run(b["id"], "left mid-run")
    bps.begin_run(running)
    old = time.time() - blueprint.STALE_SECONDS - 5
    bps.db.execute("UPDATE runs SET beat=?, started=?", (old, old))
    bps.db.commit()
    live = bps.add_run(b["id"], "another live dashboard's, beaten just now")
    assert bps.reap()
    st = {r["request"]: r["status"] for r in bps.runs(b["id"])}
    assert st == {"left in a queue that died": "interrupted", "left mid-run": "interrupted",
                  "another live dashboard's, beaten just now": "queued"}
    # a Runner reaps on start, and beats its own runs so another process does not take them for dead
    bps.finish_run(live, "ok")
    runner = Runner(bps, Doer(wait=threading.Event()))
    runner.start()
    rid = runner.run_now(b["id"], "mine")["id"]
    time.sleep(0.3)
    bps.db.execute("UPDATE runs SET beat=? WHERE id=?", (old, rid))
    bps.db.commit()
    runner.bps.beat([rid])
    assert not bps.reap() and runner.running()
    runner.stop_run(b["id"])
    runner.stop()


def test_a_store_from_before_heartbeats_gets_the_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE runs(id INTEGER PRIMARY KEY AUTOINCREMENT, bp_id INTEGER, request TEXT, started REAL, "
                     "finished REAL, status TEXT, session TEXT DEFAULT '', answer TEXT DEFAULT '', error TEXT DEFAULT '', "
                     "seconds REAL DEFAULT 0, nodes TEXT DEFAULT '[]');")
    db.execute("INSERT INTO runs(bp_id, request, started, status) VALUES(1, 'x', ?, 'queued')", (time.time() - 99999,))
    db.commit()
    db.close()
    b = Blueprints(path)
    assert b.reap()          # (an old queued run, no beat: reaped by its start time)
    b.close()


def test_a_finished_run_keeps_its_seconds_and_a_readable_log_however_long(bps):
    b = bps.save("Ship", TEAM, WIRES)
    rid = bps.add_run(b["id"], "go")
    bps.db.execute("UPDATE runs SET started=? WHERE id=?", (time.time() - 42, rid))
    bps.db.commit()
    huge = "x" * 300000
    log = [{"id": "r", "title": "Research", "status": "ok", "answer": huge, "error": "", "seconds": 1.0,
            "nodes": [{"id": "s", "title": "Sub", "status": "ok", "answer": huge, "error": "", "seconds": 1.0}]}]
    bps.finish_run(rid, "ok", huge, "", "sess", log)
    run = bps.runs(b["id"])[0]
    assert 41 <= run["seconds"] <= 60
    assert len(run["answer"]) == bps.cfg["answer_cap"]
    assert run["nodes"] and run["nodes"][0]["title"] == "Research"         # (the JSON was not cut mid-way)
    assert len(run["nodes"][0]["answer"]) == bps.cfg["answer_cap"] == len(run["nodes"][0]["nodes"][0]["answer"])


def test_upstream_answers_share_the_context_fairly_and_a_cut_says_so():
    node = {"title": "Build", "kind": "agent", "desc": "build it"}
    short, long1, long2 = "S" * 300, "A" * 9000, "B" * 9000
    p = blueprint._node_prompt("the request", node, [("Short", short), ("Long1", long1), ("Long2", long2)], 8000)
    assert short in p                                   # (a short answer comes whole)
    a, b_ = p.count("A"), p.count("B")
    assert 3500 <= a <= 3900 and 3500 <= b_ <= 3900      # (the room left, split evenly: not 200 each)
    assert p.count("cut here") == 2
    # all of it fits: nothing is cut
    p = blueprint._node_prompt("r", node, [("One", "a" * 3000), ("Two", "b" * 3000)], 8000)
    assert "cut here" not in p and p.count("a" * 3000) == 1


# ---------------------------------------------------------------- a real harness does the work

def harness_for(cfg, replies):
    llm = ScriptedLLM(list(replies))   # (one scripted model for the whole team: every persona gets the same replies)
    return lambda on_event: Harness(cfg, jev=Jev(cfg, FakeSystemOne(lambda k, q, s: noul_ans(0.9) if k in ("needs_high_end_dev", "in_scope", "necessary") else None)),
                                    llm_factory=lambda p: llm, on_event=on_event)


def test_a_run_is_a_session_of_its_own_with_each_worker_a_turn(cfg):
    bps = Blueprints(cfg.workspace / "blueprint.db")
    b = bps.save("Ship", TEAM, WIRES)
    out = run_blueprint(b, "ship the page", bps.get, harness_for(cfg, [py("final('researched')"), py("final('built')")]),
                       threading.Event(), 60, cfg=bps.cfg)
    assert out["status"] == "ok" and "built" in out["answer"]
    assert out["session"] and (cfg.workspace / "sessions" / out["session"]).is_dir()
    assert len([s for s in out["nodes"] if s["status"] == "ok" and s["id"] != "__check__"]) == 2
    bps.close()


# ---------------------------------------------------------------- the dashboard's API

@pytest.fixture
def api(cfg):
    client, app = make_client(cfg, [py("final('Checked the mail.')")] * 8)
    hub = app.state.hub
    post = lambda path, body=None: client.post(f"/api/blueprint/{path}", json=body or {}, headers=auth())
    return client, app, hub, post


def test_the_blueprint_api_saves_runs_stops_and_removes(api):
    client, app, hub, post = api
    assert client.get("/api/blueprint", headers=auth()).json()["blueprints"] == []
    r = post("save", {"name": "Ship it", "nodes": TEAM, "edges": WIRES, "description": "demo"})
    assert r.status_code == 200 and r.json()["blueprint"]["name"] == "Ship it"
    bid = r.json()["blueprint"]["id"]
    # a loop is refused with the reason
    r = post("save", {"name": "Loop", "nodes": [{"id": "a"}, {"id": "b"}], "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}]})
    assert r.status_code == 400 and "loops" in r.json()["detail"]
    # run it and watch the nodes
    assert post("run", {"id": bid, "request": "ship the page"}).status_code == 200
    end = time.time() + 30
    while time.time() < end:
        runs = client.get("/api/blueprint/runs", params={"id": bid}, headers=auth()).json()["runs"]
        if runs and runs[0]["status"] not in ("running", "queued"):
            break
        time.sleep(0.1)
    assert runs[0]["status"] == "ok" and runs[0]["session"] and runs[0]["session"] != hub.harness.session
    assert [s["status"] for s in runs[0]["nodes"] if s["id"] != "__check__"] == ["ok", "ok"]
    assert (hub.cfg.workspace / "sessions" / runs[0]["session"]).is_dir()
    # an empty request is refused
    assert post("run", {"id": bid, "request": "   "}).status_code == 400
    # save it as a block and use it as one
    r = post("save", {"id": bid, "name": "Ship it", "nodes": TEAM, "edges": WIRES, "is_block": True})
    assert r.json()["blueprint"]["is_block"]
    big = post("save", {"name": "Big", "nodes": [{"id": "s", "kind": "block", "block": bid, "title": "the team"},
                                                  {"id": "f", "kind": "agent", "persona": "daily_assistant", "title": "Final"}],
                        "edges": [{"from": "s", "to": "f"}]}).json()["blueprint"]
    assert post("delete", {"id": bid}).status_code == 400        # (in use as a block)
    assert post("delete", {"id": big["id"]}).json() == {"ok": True}
    assert post("delete", {"id": bid}).json() == {"ok": True}
    assert post("delete", {"id": bid}).status_code == 404
    # the board's rev lets a page skip work
    rev = client.get("/api/blueprint", headers=auth()).json()["rev"]
    assert client.get("/api/blueprint", params={"rev": rev}, headers=auth()).json().get("unchanged") is True
    # ...and the token is needed
    assert client.get("/api/blueprint").status_code == 403


def test_a_run_does_not_touch_the_chat(api):
    client, app, hub, post = api
    bid = post("save", {"name": "Ship", "nodes": TEAM, "edges": WIRES}).json()["blueprint"]["id"]
    before = len(client.get("/api/state", headers=auth()).json()["turns"])
    post("run", {"id": bid, "request": "ship"})
    end = time.time() + 30
    while time.time() < end:
        runs = client.get("/api/blueprint/runs", params={"id": bid}, headers=auth()).json()["runs"]
        if runs and runs[0]["status"] not in ("running", "queued"):
            break
        time.sleep(0.1)
    assert runs[0]["status"] == "ok"
    assert len(client.get("/api/state", headers=auth()).json()["turns"]) == before   # (the team's session is its own)


# ---------------------------------------------------------------- the command line

def test_the_command_line_lists_shows_and_runs(tmp_path, capsys, monkeypatch):
    from jevh import config as configmod
    cfg = configmod.load_config(configmod.ROOT / "config.yaml")
    cfg.workspace = tmp_path / "ws"
    monkeypatch.setattr(configmod, "load_config", lambda *a, **k: cfg)
    bps = Blueprints(cfg.workspace / "blueprint.db")
    bps.save("Ship", TEAM, WIRES)
    assert blueprint.main(["list"]) == 0
    assert "Ship" in capsys.readouterr().out
    assert blueprint.main(["show", "1"]) == 0
    shown = capsys.readouterr().out
    assert "Research" in shown and "r -> d" in shown
    assert blueprint.main(["rm", "1"]) == 0
    assert "removed" in capsys.readouterr().out
    assert blueprint.main(["list"]) == 0
    assert "no blueprints" in capsys.readouterr().out
    assert blueprint.main(["show", "9"]) == 2      # (no such blueprint: an error, with a reason)


# ---------------------------------------------------------------- the check (docs/architecture/26-blueprint.md)

def test_a_check_that_passes_ends_the_run(bps):
    b = bps.save("Ship", TEAM, WIRES)
    h = FakeHarness(["research done", "build done", "VERDICT: PASS\nall there"])
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "ok" and out["check"]["verdict"] == "pass" and out["check"]["retries"] == 0
    assert [s["id"] for s in out["nodes"]] == ["r", "d", "__check__"]
    check_prompt = h.turns[2][0]
    assert "ship the page" in check_prompt and "build done" in check_prompt and "look it up" in check_prompt
    assert "[Check]" not in out["answer"]


def test_a_fix_redoes_that_worker_and_the_ones_after_it_then_checks_again(bps):
    b = bps.save("Ship", TEAM, WIRES)
    h = FakeHarness(["research done", "build v1", "VERDICT: FIX Research\nthe sources are missing",
                     "research v2", "build v2", "VERDICT: PASS"])
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60)
    assert [s["id"] for s in out["nodes"]] == ["r", "d", "__check__", "r", "d", "__check__"]
    redo = h.turns[3][0]
    assert "the sources are missing" in redo and "research done" in redo   # what the check found, and its last answer
    assert "research v2" in h.turns[4][0]                                   # Build works again from the new research
    assert out["check"] == {"verdict": "pass", "node": None, "note": "", "retries": 1}
    assert out["answer"].startswith("[Build]\nbuild v2")


def test_a_fix_that_still_fails_is_said_in_the_answer_after_one_redo(bps):
    b = bps.save("Ship", TEAM, WIRES)
    h = FakeHarness(["r1", "b1", "VERDICT: FIX Build\nno page", "b2", "VERDICT: FIX Build\nstill no page"])
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60)
    assert len(h.turns) == 5                                     # (check_retries: 1 - it does not loop)
    assert out["status"] == "ok" and out["check"]["verdict"] == "fix"
    assert "[Check] not met (Build, after 1 redo): still no page" in out["answer"]


def test_the_check_can_be_turned_off_and_blocks_are_not_checked_on_their_own(bps):
    b = bps.save("Ship", TEAM, WIRES)
    h = FakeHarness(["r", "d"])
    out = run_blueprint(b, "x", bps.get, lambda oe: h, threading.Event(), 60, cfg={"check": False})
    assert len(h.turns) == 2 and "check" not in out
    inner = bps.save("Inner", [{"id": "s", "kind": "agent", "title": "Scout"}], [])
    outer = bps.save("Outer", [{"id": "blk", "kind": "block", "block": inner["id"], "title": "B"}], [])
    h = FakeHarness(["scouted", "VERDICT: PASS"])
    out = run_blueprint(outer, "x", bps.get, lambda oe: h, threading.Event(), 60)
    assert len(h.turns) == 2 and [s["id"] for s in out["nodes"]] == ["blk", "__check__"]   # one check, for the whole team


def test_workers_share_a_team_folder_and_may_say_they_were_blocked(bps, tmp_path):
    b = bps.save("Ship", TEAM, WIRES)
    h = FakeHarness(["BLOCKED: no brand colours given; assumed blue", "built", "VERDICT: PASS"])
    h.session_dir = tmp_path / "sess"
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60)
    team = tmp_path / "sess" / "team"
    assert team.is_dir() and str(team) in h.turns[0][0] and "TEAM.md" in h.turns[0][0]
    assert "BLOCKED:" in h.turns[0][0]                                       # (the rule is in every worker's prompt)
    assert out["nodes"][0].get("blocked") is True and out["status"] == "ok"
    assert "no brand colours" in h.turns[1][0]                               # (the next worker sees what was assumed)


def test_the_verdict_names_a_worker_by_title_id_or_a_close_name():
    nodes = {"r": {"id": "r", "title": "Research", "persona": None}, "d": {"id": "d", "title": "Build", "persona": None}}
    assert blueprint._verdict("VERDICT: FIX **Build**\nbroken", nodes)[:2] == ("fix", "d")
    assert blueprint._verdict("verdict: fix r - thin", nodes)[:2] == ("fix", "r")
    assert blueprint._verdict("VERDICT: FIX Research worker\nthin", nodes)[:2] == ("fix", "r")
    assert blueprint._verdict("VERDICT: PASS", nodes)[:2] == ("pass", None)
    assert blueprint._verdict("looks fine to me", nodes)[0] == "unclear"


# ---------------------------------------------------------------- run options: skip a failed branch, side by side, lead

class RuleHarness:
    """A harness that answers by rule: `rule(prompt, persona) -> answer` (raising fails the node). Records its turns,
    when each started and ended, and which harness did it."""
    made: list = []

    def __init__(self, rule, name="h0", delay=0.0):
        self.rule, self.name, self.delay, self.turns, self.closes = rule, name, delay, [], 0
        self.session = f"sess-{name}"
        RuleHarness.made.append(self)

    def turn(self, prompt, force=None, model=None):
        t0 = time.time()
        time.sleep(self.delay)
        ans = self.rule(prompt, force)
        self.turns.append((prompt, force, t0, time.time()))
        return FakeResult(ans)

    def cancel(self):
        pass

    def close(self):
        self.closes += 1


def factory(rule, delay=0.0):
    RuleHarness.made = []
    n = [0]

    def make(on_event):
        n[0] += 1
        return RuleHarness(rule, f"h{n[0] - 1}", delay)
    return make


def _who(prompt):
    m = __import__("re").search(r"Your part in the workflow \(([^)]+)\)", prompt)
    return m[1] if m else ("check" if "checker" in prompt else "lead" if "You are the lead" in prompt else "?")


BRANCHES = [{"id": "a", "kind": "agent", "title": "A", "desc": "part a"},
            {"id": "a2", "kind": "agent", "title": "A2", "desc": "after a"},
            {"id": "b", "kind": "agent", "title": "B", "desc": "part b"},
            {"id": "m", "kind": "agent", "title": "M", "desc": "merge"},
            {"id": "z", "kind": "agent", "title": "Z", "desc": "after b only"}]
BWIRES = [{"from": "a", "to": "a2"}, {"from": "a2", "to": "m"}, {"from": "b", "to": "m"}, {"from": "b", "to": "z"}]


def test_a_failed_node_skips_only_what_is_downstream_of_it(bps):
    b = bps.save("Branches", BRANCHES, BWIRES)

    def rule(p, f):
        if _who(p) == "A":
            raise RuntimeError("model fell over")
        return f"did {_who(p)}"
    out = run_blueprint(b, "go", bps.get, factory(rule), threading.Event(), 60)
    st = {s["id"]: s["status"] for s in out["nodes"]}
    assert st == {"a": "error", "a2": "skipped", "m": "skipped", "b": "ok", "z": "ok"}   # (b's branch went on)
    assert out["status"] == "error" and "A:" in out["error"] and "skipped after it: A2, M" in out["error"]
    assert "check" not in out                                    # (no check of a run that failed)
    assert "[Z]\ndid Z" in out["answer"]                          # (what the branch that went on made is kept)
    # ...and with on_fail: stop, the first failure ends the run
    b = bps.save("Branches stop", BRANCHES, BWIRES, options={"on_fail": "stop"})
    out = run_blueprint(b, "go", bps.get, factory(rule), threading.Event(), 60)
    st = {s["id"]: s["status"] for s in out["nodes"]}
    assert st["a"] == "error" and st["b"] == "cancelled" and "z" in st and st["z"] == "cancelled"


def test_ready_branches_run_side_by_side_on_two_harnesses(bps):
    b = bps.save("Wide", BRANCHES, BWIRES, options={"parallel": 2, "check": False})
    out = run_blueprint(b, "go", bps.get, factory(lambda p, f: f"did {_who(p)}", delay=0.3), threading.Event(), 60)
    assert out["status"] == "ok"
    made = RuleHarness.made
    assert len(made) == 2 and out["sessions"] == ["sess-h0", "sess-h1"] and all(h.closes == 1 for h in made)
    spans = {_who(t[0]): (t[2], t[3]) for h in made for t in h.turns}
    (a0, a1), (b0, b1) = spans["A"], spans["B"]
    assert a0 < b1 and b0 < a1                                   # A and B overlapped: side by side
    assert spans["M"][0] >= max(spans["A2"][1], spans["B"][1]) - 0.01   # (M waited for both its inputs)
    # one at a time, the default: one harness, nothing overlaps
    b1_ = bps.save("Narrow", BRANCHES, BWIRES, options={"check": False})
    out = run_blueprint(b1_, "go", bps.get, factory(lambda p, f: "x", delay=0.05), threading.Event(), 60)
    assert len(RuleHarness.made) == 1 and out["sessions"] == ["sess-h0"]


@pytest.mark.parametrize("width", [4, 8])
def test_as_many_work_at_once_as_chosen(bps, width):
    """`width` workers are at work at the same moment (each waits for the others to arrive: fewer would time out), on
    exactly `width` harnesses, and never more than that with ten ready."""
    nodes = [{"id": f"n{i}", "kind": "agent", "title": f"W{i}", "desc": "own part"} for i in range(10)]
    b = bps.save("Wide", nodes, [], options={"parallel": width, "check": False})
    gate, lock, now, peak = threading.Barrier(width), threading.Lock(), [0], [0]

    def rule(p, f):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        if int(_who(p)[1:]) < width:      # (the first wave)
            gate.wait(timeout=10)
        time.sleep(0.05)
        with lock:
            now[0] -= 1
        return "done"
    out = run_blueprint(b, "go", bps.get, factory(rule), threading.Event(), 60)
    assert out["status"] == "ok" and peak[0] == width
    assert len(RuleHarness.made) == width == len(set(out["sessions"])) and all(h.closes == 1 for h in RuleHarness.made)


def test_a_lead_may_brief_as_many_as_may_work_at_once(bps):
    nodes = [{"id": f"n{i}", "kind": "agent", "title": f"W{i}", "desc": "own part"} for i in range(8)]
    for parallel, want in [(2, 4), (8, 8)]:       # (four a round, as before, unless more may work at once)
        b = bps.save("Led", nodes, [], options={"mode": "lead", "parallel": parallel, "lead_rounds": 1})
        asked = []

        def rule(p, f):
            if "You are the lead" not in p:
                return "done"
            asked.append(p)
            if len(asked) > 1:
                return '```json\n{"done": true, "answer": "all in"}\n```'
            return "```json\n" + __import__("json").dumps(
                {"assign": [{"worker": f"W{i}", "brief": "go"} for i in range(8)]}) + "\n```"
        out = run_blueprint(b, "go", bps.get, factory(rule), threading.Event(), 60)
        assert out["status"] == "ok" and f"at most {want} at once" in asked[0]
        assert len({s["id"] for s in out["nodes"] if s["id"].startswith("n")}) == want


def test_side_by_side_workers_share_the_team_folder(bps, tmp_path):
    b = bps.save("Wide", BRANCHES[:3], BWIRES[:1], options={"parallel": 2, "check": False})

    def make(on_event, n=[0]):
        h = RuleHarness(lambda p, f: "ok", f"h{n[0]}")
        h.session_dir = tmp_path / f"s{n[0]}"
        n[0] += 1
        return h
    RuleHarness.made = []
    run_blueprint(b, "go", bps.get, make, threading.Event(), 60)
    team = str(tmp_path / "s0" / "team")
    assert all(team in t[0] for h in RuleHarness.made for t in h.turns)   # (the second lane works in the first's folder)


def test_lead_mode_plans_gives_briefs_reads_and_says_done(bps):
    b = bps.save("Led", TEAM, WIRES, options={"mode": "lead", "parallel": 2})
    seen = []

    def rule(p, f):
        if "You are the lead" in p:
            seen.append(p)
            if len(seen) == 1:
                return ('Plan:\n```json\n{"assign": [{"worker": "Research", "brief": "find three facts"}, '
                        '{"worker": "Build", "brief": "make page.html"}]}\n```')
            return '```json\n{"done": true, "answer": "page.html made, with three facts"}\n```'
        return f"{_who(p)} did: " + p.split("the team's lead:\n", 1)[1][:20]
    out = run_blueprint(b, "ship the page", bps.get, factory(rule), threading.Event(), 60)
    assert out["status"] == "ok" and out["answer"] == "page.html made, with three facts"
    assert [s["id"] for s in out["nodes"] if s["status"] != "running"][:1] == ["__lead__1"]
    ids = [s["id"] for s in out["nodes"]]
    assert ids.count("r") == 1 and ids.count("d") == 1 and ids[-1] == "__lead__2" and "__check__" not in ids
    assert "Research - brief: find three facts" in seen[1] and "Research did: find three facts" in seen[1]
    assert "Research (daily_assistant)" in seen[0] and "look it up" in seen[0]   # (the lead sees its team and parts)
    work = [t for h in RuleHarness.made for t in h.turns if "You are the lead" not in t[0]]
    assert {t[1] for t in work} == {"daily_assistant", "high_end_dev"}            # (each pinned to its assistant)


def test_lead_mode_survives_a_bad_answer_and_an_unknown_worker_and_ends_on_its_last_round(bps):
    b = bps.save("Led", TEAM, WIRES, options={"mode": "lead", "lead_rounds": 2})
    asks = []

    def rule(p, f):
        if "You are the lead" not in p:
            return "worked"
        asks.append(p)
        if len(asks) == 1:
            return "I think we should research first."            # (no JSON: asked again, once)
        if len(asks) == 2:
            assert "could not be used" in p
            return '```json\n{"assign": [{"worker": "Ghost", "brief": "x"}, {"worker": "build", "brief": "do it"}]}\n```'
        if len(asks) == 3:
            assert "no worker named Ghost" in p and "This is round 2 of at most 2" in p and "last round" in p
            return '```json\n{"assign": [{"worker": "Research", "brief": "more"}]}\n```'
        return '```json\n{"done": true, "answer": "finished, partly"}\n```'
    out = run_blueprint(b, "go", bps.get, factory(rule), threading.Event(), 60)
    assert out["status"] == "ok" and out["answer"] == "finished, partly"
    assert len(asks) == 4 and "round 2 of at most 2" in asks[3] and "last round" in asks[3]


def test_options_are_checked_kept_on_edit_and_shown(bps):
    with pytest.raises(BlueprintError, match="not a mode"):
        bps.save("x", TEAM, WIRES, options={"mode": "swarm"})
    with pytest.raises(BlueprintError, match="skip or stop"):
        bps.save("x", TEAM, WIRES, options={"on_fail": "retry"})
    with pytest.raises(BlueprintError, match="from 1 to 8"):
        bps.save("x", TEAM, WIRES, options={"parallel": "lots"})
    for asked, kept in [(1, 1), (2, 2), (4, 4), (8, 8), (9, 8), (0, 1)]:         # (1 to 8 kept as chosen; past that, capped)
        assert bps.save("n", TEAM, WIRES, options={"parallel": asked})["options"] == {"parallel": kept}
        assert blueprint.options({}, {**blueprint.DEFAULTS, "parallel": asked})["parallel"] == kept   # (config.yaml's too)
    assert blueprint.options({}, blueprint.DEFAULTS)["parallel"] == 1            # (the default is still one at a time)
    b = bps.save("x", TEAM, WIRES, options={"mode": "lead", "parallel": 2})
    b = bps.save("x renamed", TEAM, WIRES, bid=b["id"])                          # (options not given: kept)
    assert b["options"]["mode"] == "lead"
    eff = blueprint.options(b, blueprint.DEFAULTS)
    assert eff["mode"] == "lead" and eff["on_fail"] == "skip" and eff["check"] is True and eff["parallel"] == 2


# ---------------------------------------------------------------- lead nodes: several nodes wired into one that leads them

LED = [{"id": "scout", "kind": "agent", "title": "Scout", "desc": "find the brief"},
       {"id": "res", "kind": "agent", "title": "Research", "desc": "facts", "persona": "daily_assistant"},
       {"id": "art", "kind": "agent", "title": "Art", "desc": "pictures"},
       {"id": "dir", "kind": "agent", "title": "Director", "desc": "make the page", "persona": "high_end_dev", "lead": True},
       {"id": "pub", "kind": "agent", "title": "Publish", "desc": "post it"}]
LWIRES = [{"from": "scout", "to": "res"}, {"from": "res", "to": "dir"}, {"from": "art", "to": "dir"},
          {"from": "dir", "to": "pub"}]


def _led_rule(lead_answers):
    asks = []

    def rule(p, f):
        if "You are the lead" in p:
            asks.append((p, f))
            return lead_answers[min(len(asks), len(lead_answers)) - 1]
        if "checker" in p:
            return "VERDICT: PASS"
        return f"{_who(p)} done"
    return rule, asks


ASSIGN_BOTH = ('```json\n{"assign": [{"worker": "Research", "brief": "three facts"}, '
               '{"worker": "Art", "brief": "one picture"}]}\n```')
DONE = '```json\n{"done": true, "answer": "page made from the facts and the picture"}\n```'


def test_a_lead_node_leads_the_nodes_wired_into_it(bps):
    b = bps.save("Led page", LED, LWIRES)
    rule, asks = _led_rule([ASSIGN_BOTH, DONE])
    out = run_blueprint(b, "make a page", bps.get, factory(rule), threading.Event(), 60)
    assert out["status"] == "ok"
    ran = [s["id"] for s in out["nodes"] if s["status"] in ("ok", "error")]
    assert ran == ["scout", "res", "art", "dir", "pub", "__check__"]   # (Research and Art ran when Director gave them work)
    lead_p, lead_persona = asks[0]
    assert lead_persona == "high_end_dev"                                # (the lead node's own assistant leads)
    assert "Research (daily_assistant)" in lead_p and "Art (Jev routes)" in lead_p and "- Scout (" not in lead_p
    assert "Your own part in the workflow:\nmake the page" in lead_p
    assert "Scout (into Research)" in lead_p and "Scout done" in lead_p   # (its team's inputs)
    work = {_who(t[0]): t[0] for h in RuleHarness.made for t in h.turns}
    assert "three facts" in work["Research"] and "Scout done" in work["Research"]   # (a member keeps its own inputs)
    assert "page made from the facts" in work["Publish"]                 # (downstream sees the lead's done answer)
    dir_step = [s for s in out["nodes"] if s["id"] == "dir" and s["status"] == "ok"][0]
    assert dir_step["led"] == ["Research", "Art"]


def test_a_nodes_model_pin_reaches_its_turns_and_the_check_stays_default(bps):
    """Every node's `model` rides into its own turn (worker and lead alike); the final check turn keeps
    the harness's default resolution - no override - because it is the run's independent gate."""
    dir_model = {"provider": "anthropic", "model": "claude-opus-5", "effort": "high"}
    res_model = {"provider": "qwen4-q8-strata-3090", "model": "qwen4-35b-a3b-q8_0", "think": "unlimited"}
    nodes = [{"id": "scout", "kind": "agent", "title": "Scout", "desc": "find the brief"},
             {"id": "res", "kind": "agent", "title": "Research", "desc": "facts", "persona": "daily_assistant",
              "model": res_model},
             {"id": "dir", "kind": "agent", "title": "Director", "desc": "make the page",
              "persona": "high_end_dev", "lead": True, "model": dir_model}]
    wires = [{"from": "scout", "to": "res"}, {"from": "res", "to": "dir"}]
    b = bps.save("Pinned lead", nodes, wires)

    class Rule(FakeHarness):
        """Answers by rule (lead plans, then done; the check passes) and records who each turn was and
        which model override it was given."""
        def __init__(self):
            super().__init__([])
            self.seen, self._leads = [], 0

        def turn(self, prompt, force=None, model=None):
            who = "lead" if "You are the lead" in prompt else "check" if "checker" in prompt else _who(prompt)
            self.seen.append((who, model))
            if who == "lead":
                self._leads += 1
                return FakeResult(ASSIGN_BOTH if self._leads == 1 else DONE)
            if who == "check":
                return FakeResult("VERDICT: PASS")
            return FakeResult(f"{who} done")

    h = Rule()
    out = run_blueprint(b, "make a page", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "ok"
    by_who: dict[str, list] = {}
    for who, model in h.seen:
        by_who.setdefault(who, []).append(model)
    assert by_who["Research"] == [res_model]              # the worker's turn ran on its own pin
    assert by_who["Scout"] == [None]                      # (a node without a model pins nothing)
    assert by_who["lead"] == [dir_model, dir_model]       # the lead-marked node's model led its turns
    assert by_who["check"] == [None]                      # the check turn: no override, default resolution


def test_a_check_that_faults_a_team_member_redoes_its_lead(bps):
    b = bps.save("Led page", LED, LWIRES)
    asks, checks = [], []

    def rule(p, f):
        if "You are the lead" in p:
            asks.append(p)
            return ASSIGN_BOTH if len(asks) % 2 == 1 else DONE
        if "checker" in p:
            checks.append(p)
            return "VERDICT: FIX Art\nthe picture is missing" if len(checks) == 1 else "VERDICT: PASS"
        return f"{_who(p)} done"
    out = run_blueprint(b, "make a page", bps.get, factory(rule), threading.Event(), 60)
    assert out["check"]["verdict"] == "pass" and out["check"]["retries"] == 1
    assert "the picture is missing" in asks[2]              # (Director leads again, told what the check found)
    redo = [s["id"] for s in out["nodes"] if s.get("redo")]
    assert redo == ["dir"] and [s["id"] for s in out["nodes"]].count("pub") >= 2


def test_lead_nodes_are_checked_when_saved(bps):
    with pytest.raises(BlueprintError, match="nothing is wired into it"):
        bps.save("x", [{"id": "a", "lead": True}, {"id": "b"}], [{"from": "a", "to": "b"}])
    with pytest.raises(BlueprintError, match="two leads"):
        bps.save("x", [{"id": "m"}, {"id": "l1", "lead": True}, {"id": "l2", "lead": True}],
                 [{"from": "m", "to": "l1"}, {"from": "m", "to": "l2"}])
    inner = bps.save("inner", [{"id": "i"}], [])
    with pytest.raises(BlueprintError, match="only an assistant can lead"):
        bps.save("x", [{"id": "m"}, {"id": "k", "kind": "block", "block": inner["id"], "lead": True}],
                 [{"from": "m", "to": "k"}])
    with pytest.raises(BlueprintError, match="lead mode already has one lead"):
        bps.save("x", LED, LWIRES, options={"mode": "lead"})
    b = bps.save("ok", LED, LWIRES)
    assert [n["id"] for n in b["nodes"] if n.get("lead")] == ["dir"] and blueprint.teams(b["nodes"], b["edges"]) == {
        "dir": ["res", "art"]}


def test_a_lead_can_lead_a_lead(bps):
    nodes = [{"id": "w", "title": "Writer"}, {"id": "sub", "title": "Editor", "lead": True},
             {"id": "top", "title": "Chief", "lead": True}]
    b = bps.save("Two levels", nodes, [{"from": "w", "to": "sub"}, {"from": "sub", "to": "top"}], options={"check": False})
    calls = {"Chief": [], "Editor": []}

    def rule(p, f):
        if "You are the lead" in p:
            who = "Editor" if "- Writer (" in p else "Chief"
            calls[who].append(p)
            if len(calls[who]) == 1:
                worker, brief = ("Writer", "write it") if who == "Editor" else ("Editor", "get it written")
                return f'```json\n{{"assign": [{{"worker": "{worker}", "brief": "{brief}"}}]}}\n```'
            return DONE
        return "Writer did it"
    out = run_blueprint(b, "a story", bps.get, factory(rule), threading.Event(), 60)
    assert out["status"] == "ok"
    titles = [s["title"] for s in out["nodes"] if s["status"] == "ok"]
    assert titles == ["Writer", "Editor", "Chief"]
    assert "Your brief from the lead above you:\nget it written" in calls["Editor"][0]
    assert "Writer did it" in calls["Editor"][1] and "page made" in calls["Chief"][1]


# ---------------------------------------------------------------- hand-offs as files

class FileHarness(FakeHarness):
    """A worker that makes files in the team folder as it answers: `makes` is one {path: text} per turn."""

    def __init__(self, answers, makes, session_dir):
        super().__init__(answers)
        self.makes, self.session_dir = list(makes), session_dir

    def turn(self, prompt, force=None, model=None):
        for rel, text in (self.makes.pop(0) if self.makes else {}).items():
            f = self.session_dir / "team" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")
        return super().turn(prompt, force, model)


def test_the_next_worker_is_told_the_files_the_last_one_made_with_their_sizes(bps, tmp_path):
    b = bps.save("Ship", TEAM, WIRES)
    h = FileHarness(["researched", "built", "VERDICT: PASS"],
                    [{"notes/facts.md": "x" * 2048, "TEAM.md": "the notes"}, {"index.html": "<p>hi</p>"}], tmp_path / "sess")
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60)
    assert out["status"] == "ok"
    first, second = h.turns[0][0], h.turns[1][0]
    assert "Files the workers wired into you" not in first                    # (nothing came before the first)
    assert "[Research]" in second and "notes/facts.md (2048 bytes, new)" in second
    assert "TEAM.md (" not in second                                           # (the notes file is the team's, not a result)
    assert "index.html" not in second                                          # (its own files are not told to itself)


def test_a_changed_file_is_called_changed_and_a_cut_list_counts_the_rest(tmp_path):
    team = tmp_path / "team"
    team.mkdir()
    (team / "a.txt").write_text("one", encoding="utf-8")
    before = blueprint._snapshot(team)
    (team / "a.txt").write_text("one and more", encoding="utf-8")
    (team / "b.txt").write_text("b", encoding="utf-8")
    assert blueprint._made(before, blueprint._snapshot(team)) == [("a.txt", 12, "changed"), ("b.txt", 1, "new")]
    many = [(f"f{i:03}.txt", 5, "new") for i in range(blueprint.MAX_FILES_LISTED + 5)]
    lines = blueprint._file_lines(many)
    assert lines.count("\n") == blueprint.MAX_FILES_LISTED and lines.endswith("... and 5 more")
    assert blueprint._file_lines([("big.bin", 3 * 1048576, "new")]).strip() == "big.bin (3072 KB, new)"
    assert blueprint._snapshot(None) == {}


def test_without_files_the_prompt_is_as_before():
    node = {"title": "Build", "kind": "agent", "desc": "build it"}
    plain = blueprint._node_prompt("r", node, [("A", "x")], 8000, Path("/t"), upstream_files=[("A", [])])
    assert "Files the workers" not in plain and plain == blueprint._node_prompt("r", node, [("A", "x")], 8000, Path("/t"))


# ---------------------------------------------------------------- acceptance criteria up front

def test_workers_are_told_what_done_means_when_the_blueprint_asks_for_it(bps, tmp_path):
    b = bps.save("Ship", TEAM, WIRES, options={"accept": True})
    assert b["options"]["accept"] is True
    h = FakeHarness(["a", "b", "VERDICT: PASS"])
    run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60, cfg=bps.cfg)
    assert all("What done means" in p for p, _ in h.turns[:2]) and "What done means" not in h.turns[2][0]   # (not the checker)
    off = bps.save("Ship quietly", TEAM, WIRES)                      # (off by default: measured slower for no gain)
    h2 = FakeHarness(["a", "b", "VERDICT: PASS"])
    run_blueprint(off, "ship the page", bps.get, lambda oe: h2, threading.Event(), 60, cfg=bps.cfg)
    assert not any("What done means" in p for p, _ in h2.turns)


def test_the_acceptance_note_is_part_of_the_prompt_only_when_asked():
    node = {"title": "Build", "kind": "agent", "desc": "build it"}
    assert "What done means" in blueprint._node_prompt("r", node, [], 8000, accept=True)
    assert "What done means" not in blueprint._node_prompt("r", node, [], 8000)
    assert blueprint.options({"options": {}}, {"accept": True})["accept"] is True
    assert blueprint.options({"options": {}}, {})["accept"] is False


# ---------------------------------------------------------------- watching a team work

class Task:
    def __init__(self, to, parent=None):
        self.to, self.parent = to, parent


def test_the_events_worth_watching_become_activity_lines_and_the_rest_are_dropped():
    node = {"id": "n1", "title": "Research"}
    a = blueprint.activity("code", {"persona": "daily_assistant", "step": 3, "code": "web.search('x')"}, node)
    assert a["node"] == "n1" and a["title"] == "Research" and a["kind"] == "code" and a["step"] == 3
    assert a["text"] == "web.search('x')" and a["persona"] == "daily_assistant"
    out = blueprint.activity("output", {"step": 3, "output": "boom", "error": True}, node)
    assert out["error"] is True
    assert blueprint.activity("question", {"task": Task("p"), "question": {"question": "Which folder?"}}, node)["text"] == "Which folder?"
    assert blueprint.activity("start", {"task": Task("p"), "model": "m"}, node)["persona"] == "p"
    assert blueprint.activity("start", {"task": Task("p", parent=1), "model": "m"}, node) is None   # (a hand-off's start)
    for kind in ("tokens", "memory", "route", "timing"):
        assert blueprint.activity(kind, {"text": "x"}, node) is None
    assert blueprint.activity("narrate", {"text": "   "}, node) is None                    # nothing to say
    long = blueprint.activity("output", {"output": "x" * 5000}, node)["text"]
    assert len(long) < 1300 and "more characters" in long


class ChattyHarness(FakeHarness):
    """A fake harness that, like the real one, sends events while it works a turn."""
    def __init__(self, on_event, answers=None):
        super().__init__(answers)
        self.on_event = on_event

    def turn(self, prompt, force=None, model=None):
        self.on_event("code", {"persona": force or "routed", "step": 1, "code": f"print('working for {force}')"})
        self.on_event("tokens", {"n": 5})
        return super().turn(prompt, force, model)


def test_a_running_team_reports_what_each_worker_does_under_its_node(bps):
    b = bps.save("Ship", TEAM, WIRES)
    seen = []
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: ChattyHarness(oe, ["research done", "build done", "VERDICT: PASS"]),
                        threading.Event(), 60, on_activity=seen.append)
    assert out["status"] == "ok"
    titles = [a["title"] for a in seen]
    assert titles == ["Research", "Build", "Check"]                       # each line under the node that was working
    assert all(a["kind"] == "code" for a in seen)                         # (token counts are not shown)
    assert "working for daily_assistant" in seen[0]["text"] and "working for high_end_dev" in seen[1]["text"]


def test_a_broken_watcher_never_breaks_the_run(bps):
    b = bps.save("Ship", TEAM, WIRES)
    def boom(item):
        raise RuntimeError("page gone")
    out = run_blueprint(b, "ship the page", bps.get, lambda oe: ChattyHarness(oe), threading.Event(), 60, on_activity=boom)
    assert out["status"] == "ok"


# ---------------------------------------------------------------- time: shares, and work kept at the limit

class ClockHarness(FakeHarness):
    """Records the deadline each turn was given."""
    def __init__(self, answers=None):
        super().__init__(answers)
        self.deadlines, self.deadline = [], None

    def turn(self, prompt, force=None, model=None):
        self.deadlines.append(self.deadline)
        return super().turn(prompt, force, model)


def test_each_worker_gets_a_fair_share_of_the_teams_time_never_all_of_it(bps):
    b = bps.save("Ship", TEAM, WIRES)
    h = ClockHarness(["research done", "build done", "VERDICT: PASS"])
    t0 = time.time()
    run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60 * 60, cfg={"timeout_minutes": 60})
    first, second, check = (d - t0 for d in h.deadlines)
    assert 19 * 60 < first < 21 * 60          # 3 to do (two workers and the check): a third of the hour
    assert 19 * 60 < second < 31 * 60         # then 2 to do: half of what is left
    assert check < 60 * 60 and all(d is not None for d in h.deadlines)


@pytest.mark.slow
def test_a_lead_that_runs_out_of_time_keeps_what_its_team_finished(bps):
    nodes = [{"id": "d", "kind": "agent", "persona": "high_end_dev", "title": "Director", "desc": "lead it", "lead": True, "x": 0, "y": 0},
             {"id": "a", "kind": "agent", "persona": "daily_assistant", "title": "Art", "desc": "draw", "x": 0, "y": 0},
             {"id": "q", "kind": "agent", "persona": "daily_assistant", "title": "QA", "desc": "test", "x": 0, "y": 0}]
    b = bps.save("Game", nodes, [{"from": "a", "to": "d"}, {"from": "q", "to": "d"}], options={"check": False})
    stop = threading.Event()

    class Slow(FakeHarness):
        def turn(self, prompt, force=None, model=None):
            if "QA" in prompt and "brief" in prompt.lower() and len(self.turns) >= 2:
                stop.wait(5)                  # QA never finishes in time
            return super().turn(prompt, force, model)
    h = Slow(['{"assign": [{"worker": "Art", "brief": "draw the hero"}]}', "hero.png drawn",
              '{"assign": [{"worker": "QA", "brief": "try to break it"}]}'])
    out = run_blueprint(b, "build a game", bps.get, lambda oe: h, threading.Event(), 1.5, cfg={"timeout_minutes": 0.025})
    stop.set()
    assert out["status"] == "error" and "stopped after" in out["error"]
    assert "hero.png drawn" in out["answer"] and "What the team had finished" in out["answer"]


def test_the_check_runs_the_work_and_cites_evidence_by_default_and_the_old_check_is_an_option(bps):
    p = blueprint._check_prompt("make a game", {"nodes": TEAM}, "done", None)
    assert "RUN the work" in p and "evidence" in p and "Do not change, fix or add any file" in p
    old = blueprint._check_prompt("make a game", {"nodes": TEAM}, "done", None, "read")
    assert "RUN the work" not in old and "VERDICT: PASS" in old
    b = bps.save("Ship", TEAM, WIRES, options={"check_mode": "read"})
    assert blueprint.options(b, bps.cfg)["check_mode"] == "read"
    assert blueprint.options(bps.save("Two", TEAM, WIRES), bps.cfg)["check_mode"] == "run"
    with pytest.raises(blueprint.BlueprintError, match="check mode"):
        bps.save("Bad", TEAM, WIRES, options={"check_mode": "vibes"})
    h = FakeHarness(["r", "b", "VERDICT: PASS\n- [x] it runs - ran it"])
    run_blueprint(b, "ship", bps.get, lambda oe: h, threading.Event(), 60)
    assert "RUN the work" not in h.turns[-1][0]                         # (this one asked for the old check)


def test_each_team_worker_starts_fresh_instead_of_continuing_the_last_workers_conversation(cfg):
    """The chat's follow-up rules carried the previous worker's whole conversation into every turn after the first
    (team workers sent ~50k tokens a call, one assistant 9-33k): a team's turns are isolated."""
    bps = Blueprints(cfg.workspace / "blueprint.db")
    same = [dict(n, persona="daily_assistant") for n in TEAM]          # (the same assistant twice: the carried case)
    b = bps.save("Ship", same, WIRES, options={"check": False})
    llm = ScriptedLLM([py("print('SECRET-FROM-RESEARCH-STEP')\nfinal('researched')"), py("final('built')")])
    make = lambda on_event: Harness(cfg, jev=Jev(cfg, FakeSystemOne(lambda k, q, s: noul_ans(0.9) if k in ("needs_high_end_dev", "in_scope", "necessary") else None)),
                                    llm_factory=lambda p: llm, on_event=on_event)
    out = run_blueprint(b, "ship the page", bps.get, make, threading.Event(), 60, cfg=bps.cfg)
    assert out["status"] == "ok" and "built" in out["answer"]
    second = llm.seen[-1]
    assert not any("SECRET-FROM-RESEARCH-STEP" in str(m.get("content")) for m in second)   # not the last worker's steps
    assert any("researched" in str(m.get("content")) for m in second)                     # but its answer, as handed on


def test_a_weighted_worker_gets_more_of_the_teams_time(bps):
    """One owner builds the whole program (weight 3), a helper and the check get the rest."""
    nodes = [dict(TEAM[0], weight=3), TEAM[1]]
    b = bps.save("Ship", nodes, WIRES)
    assert b["nodes"][0]["weight"] == 3
    h = ClockHarness(["built", "helped", "VERDICT: PASS"])
    t0 = time.time()
    run_blueprint(b, "ship the page", bps.get, lambda oe: h, threading.Event(), 60 * 60, cfg={"timeout_minutes": 60})
    first = h.deadlines[0] - t0
    assert 35 * 60 < first < 37 * 60          # 3 of 5 (3 + 1 + the check): 36 minutes, not 20


# ---------------------------------------------------------------- time: workers side by side spend the same minutes

def _agent(nid, **kw):
    return {"id": nid, "kind": "agent", "persona": "daily_assistant", "title": nid.title(), "desc": f"do {nid}", "x": 0, "y": 0, **kw}


def _run_of(bps, nodes, edges, minutes=100, **opts):
    """A _Run on this blueprint with its clock just started (no worker runs), to ask for shares."""
    b = bps.save("T", nodes, edges, options=opts)
    r = blueprint._Run(b, "go", bps.get, FakeHarness(), lambda: FakeHarness(), threading.Event(),
                       {**bps.cfg, "timeout_minutes": minutes}, None, 0, threading.Event(), time.time(), None)
    return r, (lambda nid=None: (r.share(nid) - time.time()) / 60)


PARTS = ["a", "b", "c", "d"]
FAN = [_agent("plan")] + [_agent(p) for p in PARTS] + [_agent("finish")]
FAN_WIRES = [{"from": "plan", "to": p} for p in PARTS] + [{"from": p, "to": "finish"} for p in PARTS]


def test_four_parts_at_once_share_one_stretch_of_the_time_not_a_quarter_each(bps):
    """Live (2026-12-22, a game built by a team): four parts side by side got 20 of 100 minutes each."""
    run, share = _run_of(bps, FAN, FAN_WIRES, parallel=4, check=False)
    assert share("plan") == pytest.approx(100 / 3, abs=0.5)              # plan, the parts together, finish
    run.answers["plan"] = "planned"
    assert all(share(p) == pytest.approx(50, abs=0.5) for p in PARTS)    # the parts together, then finish
    run.answers.update({p: "done" for p in PARTS})
    assert share("finish") > 98
    one, alone = _run_of(bps, FAN, FAN_WIRES, parallel=1, check=False)
    one.answers["plan"] = "planned"
    assert alone("a") == pytest.approx(25, abs=0.5)                      # one at a time: a quarter, as it was (the floor)


def test_more_ready_parts_than_lanes_take_a_second_wave_and_weights_still_count(bps):
    run, share = _run_of(bps, FAN, FAN_WIRES, parallel=2, check=False)
    run.answers["plan"] = "planned"
    assert share("a") == pytest.approx(100 / 3, abs=0.5)                 # a+b, c+d, finish
    heavy = [dict(n, weight=3) if n["id"] == "a" else n for n in FAN]
    run, share = _run_of(bps, heavy, FAN_WIRES, parallel=4, check=True)
    run.answers["plan"] = "planned"
    assert share("a") == pytest.approx(60, abs=0.5)                      # the wave is as long as its heaviest: 3 of 3+1+1
    assert share("b") == pytest.approx(25, abs=0.5)                      # a light part beside it still gets less


def test_a_leaders_team_at_once_leaves_the_leader_time_to_read_and_finish(bps):
    nodes = [_agent("boss", lead=True)] + [_agent(p) for p in PARTS]
    wires = [{"from": p, "to": "boss"} for p in PARTS]
    run, share = _run_of(bps, nodes, wires, parallel=4, check=False)
    assert share("a") == pytest.approx(50, abs=0.5) and share() == pytest.approx(50, abs=0.5)
    run, share = _run_of(bps, [_agent(p) for p in PARTS], [], parallel=4, check=False, mode="lead")
    assert share("a") == pytest.approx(50, abs=0.5)                      # lead mode: never all of it, the lead comes back
    run, share = _run_of(bps, nodes + [_agent("e")], wires, parallel=2, check=False)
    assert share("e") == pytest.approx(25, abs=0.5)                      # the leader's team has one lane beside `e`: 1+4


def test_a_team_that_works_one_at_a_time_gets_the_same_shares_as_before(bps):
    rnd = random.Random(7)
    for case in range(60):
        n = rnd.randint(1, 8)
        nodes = [_agent(f"n{i}", weight=rnd.choice([0.5, 1, 1, 2, 3])) for i in range(n)]
        wires = [{"from": f"n{i}", "to": f"n{j}"} for i in range(n) for j in range(i + 1, n) if rnd.random() < 0.3]
        lead = rnd.random() < 0.4 and [e["to"] for e in wires]
        if lead:
            boss = rnd.choice(lead)
            next(x for x in nodes if x["id"] == boss)["lead"] = True
        check = rnd.random() < 0.5
        run, share = _run_of(bps, nodes, wires, parallel=1, check=check)
        for x in rnd.sample(run.seq, rnd.randint(0, n - 1)):
            run.answers[x] = "done"
        w = {x["id"]: float(x.get("weight", 1)) for x in run.bp["nodes"]}
        before = sum(w[x] for x in run.seq if x not in run.answers) + (1 if check else 0)
        for x in [y for y in run.seq if y not in run.answers] + [None]:
            mine = w[x] if x else 1.0
            assert share(x) == pytest.approx(min(99.5, 100 * max(mine / max(1.0, before), 0.25)), abs=0.1), (case, x)


def test_the_parts_of_a_real_run_are_told_the_longer_deadline(bps):
    b = bps.save("Ship", FAN, FAN_WIRES, options={"parallel": 4, "check": False, "board": False})
    made, lock = [], threading.Lock()

    def make(on_event):
        h = ClockHarness([f"ok {i}" for i in range(6)])
        with lock:
            made.append(h)
        return h
    t0 = time.time()
    out = run_blueprint(b, "ship it", bps.get, make, threading.Event(), 60 * 60, cfg={"timeout_minutes": 60})
    assert out["status"] == "ok" and len(made) == 4
    mins = sorted((d - t0) / 60 for h in made for d in h.deadlines)
    assert mins[0] == pytest.approx(20, abs=0.5) and all(m == pytest.approx(30, abs=0.5) for m in mins[1:5]) and mins[5] > 58


# ---------------------------------------------------------------- a loop: back to an earlier node while the review says so

LOOP = [{"id": "lead", "kind": "agent", "title": "Lead", "desc": "plan"}, {"id": "x", "kind": "agent", "title": "X", "desc": "part x"},
        {"id": "y", "kind": "agent", "title": "Y", "desc": "part y"}, {"id": "rev", "kind": "agent", "title": "Review", "desc": "review it"},
        {"id": "pub", "kind": "agent", "title": "Publish", "desc": "publish it"}]
LOOP_WIRES = [{"from": "lead", "to": "x"}, {"from": "lead", "to": "y"}, {"from": "x", "to": "rev"}, {"from": "y", "to": "rev"}, {"from": "rev", "to": "pub"}]


def _loop_run(bps, reviews, nodes=LOOP, wires=LOOP_WIRES, timeout=6000, get=None, **opts):
    b = bps.save("Looped", nodes, wires, options={"loop": {"from": "rev", "to": "lead", "passes": 3}, **opts})
    left, seen = list(reviews), []

    def rule(p, f):
        who = _who(p)
        seen.append((who, p))
        return left.pop(0) if who == "Review" else f"{who} answer {sum(w == who for w, _ in seen)}"
    out = run_blueprint(b, "make it", bps.get, factory(rule), timeout=timeout, cfg={"timeout_minutes": timeout / 60})
    return out, seen


def test_the_review_goes_back_to_where_the_loop_starts_until_it_passes(bps):
    out, seen = _loop_run(bps, ["the snow is grey\nVERDICT: AGAIN", "good\nVERDICT: PASS"])
    assert [w for w, _ in seen] == ["Lead", "X", "Y", "Review", "Lead", "X", "Y", "Review", "Publish"]   # (what follows waits)
    assert out["status"] == "ok" and out["loop"] == {"passes": 2, "of": 3, "verdict": "pass"} and "check" not in out
    assert "[Review by Review] passed on pass 2 of at most 3" in out["answer"]
    first, again = [p for w, p in seen if w == "Lead"]
    assert "the snow is grey" not in first and "pass" not in first.split("team")[0]
    assert "This is pass 2 of at most 3" in again and "the snow is grey" in again and "by name (X, Y)" in again
    assert "Lead answer 1" in again                                       # (its own answer of the last pass)
    x2 = [p for w, p in seen if w == "X"][1]
    assert "the snow is grey" in x2 and "Lead answer 2" in x2 and "If nothing is asked of you" in x2
    r1, r2 = [p for w, p in seen if w == "Review"]
    assert "VERDICT: AGAIN" in r1 and "First check, point by point" not in r1 and "First check, point by point" in r2
    assert "VERDICT" not in seen[-1][1].split("What the workers")[0]
    assert [s["pass"] for s in out["nodes"] if s["id"] == "x"] == [1, 2] and [s.get("redo") for s in out["nodes"] if s["id"] == "x"] == [None, True]


def test_a_loop_ends_after_its_passes_and_says_what_is_left(bps):
    out, seen = _loop_run(bps, ["a\nVERDICT: AGAIN", "b\nVERDICT: AGAIN", "still c\n**VERDICT:** AGAIN"], nodes=LOOP[:4], wires=LOOP_WIRES[:4])
    assert sum(w == "Review" for w, _ in seen) == 3 and out["loop"]["verdict"] == "again" and out["status"] == "ok"
    assert "still c" in out["answer"] and "not passed after 3 passes; the review says what is left" in out["answer"]
    assert "This was the last pass" in seen[-1][1] and "This was the last pass" not in seen[3][1]


def test_a_review_without_a_verdict_is_asked_for_one(bps):
    out, seen = _loop_run(bps, ["I like it all."])
    assert [w for w, _ in seen][:5] == ["Lead", "X", "Y", "Review", "?"]
    assert "I like it all." in seen[4][1] and "one line" in seen[4][1]
    assert out["loop"]["passes"] == 3 or out["status"] != "ok"            # (no clear answer: another pass)


@pytest.mark.parametrize("text, want", [("VERDICT: PASS", "pass"), ("x\n**VERDICT: AGAIN**", "again"), ("VERDICT: `PASS`", "pass"),
                                        ("[A]\nVERDICT: PASS\n\n[B]\nVERDICT: AGAIN", "again"), ("pass, I think", ""), ("", "")])
def test_what_a_review_decides(text, want):
    assert blueprint._loop_verdict(text) == want


def test_no_other_pass_is_begun_without_time_for_it(bps):
    out, seen = _loop_run(bps, ["bad\nVERDICT: AGAIN"] * 3, timeout=300)
    assert sum(w == "Review" for w, _ in seen) == 1 and "there was no time for another pass" in out["answer"]
    assert seen[-1][0] == "Publish" and out["status"] == "ok"


def test_a_pass_that_fails_keeps_what_the_one_before_made(bps):
    b = bps.save("Looped", LOOP[:4], LOOP_WIRES[:4], options={"loop": {"from": "rev", "to": "lead", "passes": 3}})
    n = [0]

    def rule(p, f):
        n[0] += 1
        if n[0] == 6:
            raise RuntimeError("broke")
        return "the first review\nVERDICT: AGAIN" if _who(p) == "Review" else "fine"
    out = run_blueprint(b, "make it", bps.get, factory(rule), timeout=6000, cfg={"timeout_minutes": 100})
    assert out["status"] == "error" and "the first review" in out["answer"] and out["loop"]["passes"] == 2


def test_a_panel_used_as_a_step_can_be_the_reviewer(bps, tmp_path):
    panel = bps.save("Panel", [{"id": "c1", "kind": "agent", "title": "Critic", "desc": "judge"}, {"id": "h", "kind": "agent", "title": "Head", "desc": "sum up"}],
                     [{"from": "c1", "to": "h"}])
    nodes = [*LOOP[:3], {"id": "rev", "kind": "block", "block": panel["id"]}]
    b = bps.save("With panel", nodes, LOOP_WIRES[:4], options={"loop": {"from": "rev", "to": "lead", "passes": 2}})
    seen, said, deadlines = [], ["too dark\nVERDICT: AGAIN", "VERDICT: PASS"], []

    class H(RuleHarness):
        def turn(self, prompt, force=None, model=None):
            deadlines.append((_who(prompt), round((self.deadline - time.time()) / 60)))
            return super().turn(prompt, force, model)

    def rule(p, f):
        seen.append((_who(p), p))
        return said.pop(0) if _who(p) == "Head" else "ok"
    out = run_blueprint(b, "make it", bps.get, lambda oe: H(rule), timeout=6000, cfg={"timeout_minutes": 100}, team_dir=tmp_path)
    assert [w for w, _ in seen] == ["Lead", "X", "Y", "Critic", "Head"] * 2 and out["loop"]["verdict"] == "pass"
    head = [p for w, p in seen if w == "Head"]
    assert "Only the one who gives this team's final answer" in head[0] and "too dark" in head[1]
    assert (tmp_path / "REVIEWS.md").read_text(encoding="utf-8").startswith("## Pass 1: to be fixed\n\n[Head]\ntoo dark")
    # nobody in the first pass is told the whole run's time, the panel's own workers included (they were)
    assert max(m for _, m in deadlines[:4]) <= 25 and deadlines[4][1] <= 50, deadlines


def test_each_pass_has_its_part_of_the_time(bps):
    b = bps.save("Looped", LOOP[:4], LOOP_WIRES[:4], options={"loop": {"from": "rev", "to": "lead", "passes": 3}, "parallel": 2})
    r = blueprint._Run(b, "", bps.get, None, lambda: None, threading.Event(), {"timeout_minutes": 90}, None, 0, threading.Event(), time.time(), None)
    mins = lambda n: round((r.share(n) - time.time()) / 60)                # noqa: E731
    assert mins("lead") == 10                                              # (3 passes of lead, x beside y, review: 9 stretches)
    r.answers.update(lead="1", x="1", y="1")
    r.t_start -= 20 * 60
    assert mins("rev") == 10
    r.pass_no, r.answers = 3, {}
    r.t_start -= 40 * 60
    assert mins("lead") == 10                                              # (30 minutes left for the last three)


def test_a_loop_is_checked_against_the_drawing(bps):
    def save(loop, nodes=LOOP, wires=LOOP_WIRES, **kw):
        return bps.save("L", nodes, wires, options={"loop": loop}, **kw)["options"]["loop"]
    assert save({"from": "Review", "to": "lead"}) == {"from": "rev", "to": "lead", "passes": 3}      # (by title too)
    assert save({"from": "rev", "to": "x", "passes": 99})["passes"] == blueprint.MAX_PASSES
    for loop, why in (({"from": "lead", "to": "rev"}, "must work somewhere before"), ({"from": "x", "to": "y"}, "somewhere before"),
                      ({"from": "rev", "to": "rev"}, "somewhere before"), ({"from": "rev", "to": "zz"}, "not on the canvas"), ({"to": "x"}, "which one reviews")):
        with pytest.raises(BlueprintError, match=why):
            save(loop)
    led = [{**n, **({"lead": True} if n["id"] == "rev" else {})} for n in LOOP]
    with pytest.raises(BlueprintError, match="team: loop from or to Review"):
        save({"from": "rev", "to": "x"}, nodes=led)
    b = bps.save("Keep", LOOP, LOOP_WIRES, options={"loop": {"from": "rev", "to": "lead"}, "parallel": 4})
    assert bps.save("Keep", LOOP, LOOP_WIRES, bid=b["id"])["options"]["loop"]["to"] == "lead"            # (an edit keeps it)
    gone = bps.save("Keep", LOOP[1:], [w for w in LOOP_WIRES if w["from"] != "lead"], bid=b["id"])
    assert gone["options"] == {"parallel": 4}                                                         # (its start is gone)


def test_a_leader_and_its_team_work_again_in_each_pass(bps):
    nodes = [{"id": "w", "kind": "agent", "title": "W", "desc": "do it"}, {"id": "boss", "kind": "agent", "title": "Boss", "desc": "lead", "lead": True},
             {"id": "rev", "kind": "agent", "title": "Review", "desc": "review"}]
    b = bps.save("Led", nodes, [{"from": "w", "to": "boss"}, {"from": "boss", "to": "rev"}], options={"loop": {"from": "rev", "to": "boss", "passes": 2}})
    seen, reviews = [], ["blurry\nVERDICT: AGAIN", "VERDICT: PASS"]

    def rule(p, f):
        who = _who(p)
        seen.append((who, p))
        if who == "Review":
            return reviews.pop(0)
        if "You are the lead" in p:
            return '```json\n{"done": true, "answer": "led"}\n```' if "What your workers produced so far" in p else \
                '```json\n{"assign": [{"worker": "W", "brief": "sharpen"}]}\n```'
        return "worked"
    out = run_blueprint(b, "make it", bps.get, factory(rule), timeout=6000, cfg={"timeout_minutes": 100})
    assert out["loop"] == {"passes": 2, "of": 2, "verdict": "pass"} and sum(w == "W" for w, _ in seen) == 2
    boss = [p for w, p in seen if "You are the lead" in p]
    assert "blurry" not in boss[0] and "blurry" in boss[2]


def _panel_team(bps, parallel, panel_parallel=4, **opts):
    panel = bps.save("Four critics", [{"id": f"c{i}", "kind": "agent", "title": f"C{i}", "desc": "judge"} for i in range(4)]
                     + [{"id": "h", "kind": "agent", "title": "Head", "desc": "sum up", "lead": True}],
                     [{"from": f"c{i}", "to": "h"} for i in range(4)], options={"parallel": panel_parallel})
    return bps.save("Team", [*LOOP[:3], {"id": "rev", "kind": "block", "block": panel["id"], "title": "Panel"}], LOOP_WIRES[:4],
                    options={"parallel": parallel, "check": False, **opts})


def _panel_rule(p, f):
    if "You are the lead" in p:
        return '```json\n{"done": true, "answer": "fine"}\n```' if "What your workers produced so far" in p else \
            '```json\n{"assign": [' + ", ".join(f'{{"worker": "C{i}", "brief": "look"}}' for i in range(4)) + ']}\n```'
    return "ok"


@pytest.mark.parametrize("parallel, panel, most", [(4, 4, 4), (2, 4, 2), (4, 2, 2), (4, 1, 1), (1, 4, 1)])
def test_a_block_puts_its_workers_side_by_side_in_the_lanes_that_are_free(bps, tmp_path, parallel, panel, most):
    b = _panel_team(bps, parallel, panel)
    out = run_blueprint(b, "make it", bps.get, factory(_panel_rule, delay=0.15), timeout=600, cfg={"timeout_minutes": 10}, team_dir=tmp_path)
    assert out["status"] == "ok" and "fine" in out["answer"], out
    turns = [(s, e) for h in RuleHarness.made for p, _, s, e in h.turns if _who(p) in ("C0", "C1", "C2", "C3")]
    assert len(turns) == 4 and max(sum(s <= t < e for s, e in turns) for t, _ in turns) == most
    assert len(RuleHarness.made) <= parallel                               # (no session more than the team itself may have)
    assert all(h.closes == 1 for h in RuleHarness.made)


def test_a_block_beside_others_never_takes_the_team_over_its_limit(bps, tmp_path):
    panel = _panel_team(bps, 4)["nodes"][3]["block"]
    b = bps.save("Beside", [LOOP[1], LOOP[2], {"id": "k", "kind": "block", "block": panel}], [], options={"parallel": 3, "check": False})
    out = run_blueprint(b, "make it", bps.get, factory(_panel_rule, delay=0.15), timeout=600, cfg={"timeout_minutes": 10}, team_dir=tmp_path)
    turns = [(s, e) for h in RuleHarness.made for _, _, s, e in h.turns]
    assert out["status"] == "ok" and max(sum(s <= t < e for s, e in turns) for t, _ in turns) <= 3 and len(RuleHarness.made) == 3


def test_a_block_has_the_time_its_waves_take(bps):
    b = _panel_team(bps, 4, loop={"from": "rev", "to": "lead", "passes": 2})
    r = blueprint._Run(b, "", bps.get, None, lambda: None, threading.Event(), {"timeout_minutes": 80}, None, 0, threading.Event(), time.time(), None)
    assert r._weight("rev") == 2 and round((r.share("lead") - time.time()) / 60) == 10     # (four critics at once, their head: 2 of a pass's 4)
    b = _panel_team(bps, 1)
    r = blueprint._Run(b, "", bps.get, None, lambda: None, threading.Event(), {"timeout_minutes": 80}, None, 0, threading.Event(), time.time(), None)
    assert r._weight("rev") == 5
