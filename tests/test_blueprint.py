"""Blueprints: the graph is checked before it is saved (ids, wires, blocks that exist, no loop back on itself, even
through blocks), a run is a team at work in one session (each node a turn, pinned to its assistant, seeing what the
nodes wired into it produced), blocks run in the team's session, the queue runs one blueprint at a time and can be
stopped, the dashboard's API saves, runs, stops and removes, and the command line lists and runs. All offline."""
import threading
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


# ---------------------------------------------------------------- running a team

class FakeResult:
    def __init__(self, answer):
        self.answer, self.tasks, self.cancelled = answer, [], False


class FakeHarness:
    """Stands in for a Harness: records every turn (prompt, persona) and answers as told."""
    session = "fake-session"

    def __init__(self, answers=None):
        self.turns, self.closes = [], 0
        self.answers = answers or []

    def turn(self, prompt, force=None):
        self.turns.append((prompt, force))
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
    assert [s["status"] for s in out["nodes"]] == ["ok", "ok"]
    assert [f for _, f in h.turns] == ["daily_assistant", "high_end_dev"]   # each node pinned to its assistant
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
    assert [s["status"] for s in out["nodes"]] == ["ok", "ok"]
    assert out["nodes"][0]["nodes"][0]["answer"] == "scouted"      # the block's own node log rides along
    assert "scouted" in h.turns[1][0]                               # Final sees the block's answer
    assert h.closes == 1                                            # the team's session is closed once, by the run that made it


def test_a_failed_node_stops_the_team_and_says_why(bps):
    class Boom(FakeHarness):
        def turn(self, prompt, force=None):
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


def test_stop_ends_the_running_one_and_a_queued_run_goes_on(bps):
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
    assert not runner.running()
    runner.stop()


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
    assert len([s for s in out["nodes"] if s["status"] == "ok"]) == 2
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
    assert [s["status"] for s in runs[0]["nodes"]] == ["ok", "ok"]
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
