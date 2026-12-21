"""The worker's blueprint tool: the cast it can see, composing a team from a request (chained or wired,
an assistant that is not there refused with the cast listed, duplicate titles and loops refused),
editing and removing what was saved, reading the runs, a saved team reused as a block, the harness
pointing worker REPLs at the workspace's store, and the skill that ships with the feature. All offline."""
import pytest

from jevh import blueprint as core
from jevh.blueprint import BlueprintError
from jevh.config import ROOT
from jevh.skills import load_roster, parse_skill
from jevh.tools import blueprint as tool


@pytest.fixture
def board(tmp_path, monkeypatch):
    """The worker's tool pointed at a store of its own."""
    monkeypatch.setenv("JEVH_BLUEPRINT_DB", str(tmp_path / "blueprint.db"))
    tool._reset()
    yield tool
    tool._reset()


# ---------------------------------------------------------------- the cast

def test_the_cast_is_listed_with_what_each_assistant_is_for(board):
    cast = {p["name"]: p["description"] for p in board.personas()}
    assert {"daily_assistant", "high_end_dev"} <= set(cast)
    assert all(d for d in cast.values())          # (each has a description: what Jev routes on)


# ---------------------------------------------------------------- a node's model pin

def test_create_show_and_update_round_trip_a_models_pin(board):
    m = {"provider": "anthropic", "model": "claude-opus-5", "effort": "high"}
    board.create("Pinned", "a team with a pinned model", [
        {"title": "Director", "persona": "high_end_dev", "desc": "lead", "team": ["Worker"], "model": m},
        {"title": "Worker", "desc": "do the work", "model": {"provider": "qwen4-q8-strata-3090",
                                                              "model": "qwen4-35b-a3b-q8_0", "think": "unlimited"}}])
    shown = board.show("Pinned")
    by = {w["title"]: w for w in shown["workers"]}
    assert by["Director"]["model"] == m
    assert by["Worker"]["model"] == {"provider": "qwen4-q8-strata-3090", "model": "qwen4-35b-a3b-q8_0",
                                     "think": "unlimited"}
    # update of other fields preserves the model; replacing the workers without one drops it
    board.update("Pinned", description="edited")
    assert {w["title"]: w["model"] for w in board.show("Pinned")["workers"]}["Director"] == m
    board.update("Pinned", workers=[{"title": "Director", "desc": "lead"}])
    assert board.show("Pinned")["workers"][0]["model"] is None
    # a bad block is refused by the store's validator, naming the node
    with pytest.raises(BlueprintError, match="model"):
        board.create("Bad", "x", [{"title": "W", "model": {"provider": "p"}}])
    # a block worker cannot pin a model (named by index, the tool's style)
    board.create("Inner", "an inner team", [{"title": "Solo", "desc": "works alone"}], is_block=True)
    with pytest.raises(BlueprintError, match="worker 1: only an assistant can pin a model"):
        board.create("Outer", "x", [{"title": "Team", "block": "Inner", "model": {"provider": "p", "model": "m"}}])


# ---------------------------------------------------------------- composing

def test_create_chains_the_workers_in_order(board):
    out = board.create("God Tower", "hand-painted tower defense campaign", [
        {"title": "Research", "persona": "daily_assistant", "desc": "what tower defense games do well"},
        {"title": "Story", "desc": "the campaign: non-believers vs the holy tower"},
        {"title": "Build", "persona": "high_end_dev", "desc": "build the game, hand-painted style"}])
    assert out["order"] == ["Research", "Story", "Build"]
    assert out["workers"] == 3 and out["wires"] == 2
    shown = board.show("God Tower")
    assert shown["workers"][1]["persona"] is None            # (no persona: Jev routes it at run time)
    assert "holy tower" in shown["workers"][1]["desc"]
    assert shown["wires"] == [{"from": "Research", "to": "Story"}, {"from": "Story", "to": "Build"}]


def test_create_with_wires_branches_and_merges(board):
    out = board.create("Branchy", "two start, one finish",
                       [{"title": "a"}, {"title": "b"}, {"title": "c"}],
                       wires=[["a", "c"], ["b", "c"]])
    assert out["wires"] == 2 and out["order"][-1] == "c"


def test_a_worker_may_be_a_plain_title(board):
    out = board.create("Plain", "titles only", ["Research", "Build"])
    assert out["order"] == ["Research", "Build"]


def test_an_assistant_that_is_not_there_is_refused_with_the_cast(board):
    with pytest.raises(BlueprintError, match="storyteller"):
        board.create("X", "", [{"title": "a", "persona": "storyteller"}])
    with pytest.raises(BlueprintError, match="daily_assistant"):   # (the error lists who is there)
        board.create("X", "", [{"title": "a", "persona": "storyteller"}])


def test_duplicate_titles_are_refused(board):
    with pytest.raises(BlueprintError, match="distinct"):
        board.create("X", "", [{"title": "a"}, {"title": "A"}])


def test_a_loop_is_refused(board):
    with pytest.raises(BlueprintError):
        board.create("X", "", [{"title": "a"}, {"title": "b"}], wires=[["a", "b"], ["b", "a"]])


def test_a_wire_naming_a_worker_that_is_not_there_is_refused(board):
    with pytest.raises(BlueprintError, match="not in this team"):
        board.create("X", "", [{"title": "a"}], wires=[["a", "ghost"]])


# ---------------------------------------------------------------- editing and removing

def test_update_edits_what_was_saved(board):
    b = board.create("Team", "", [{"title": "a", "desc": "old part"}])
    out = board.update("Team", description="new brief",
                       workers=[{"title": "a", "desc": "new part"}, {"title": "b", "persona": "high_end_dev"}])
    assert out["description"] == "new brief" and out["order"] == ["a", "b"]
    shown = board.show(b["id"])
    assert shown["workers"][1]["persona"] == "high_end_dev"
    assert shown["wires"] == [{"from": "a", "to": "b"}]      # (re-chained when the workers are replaced)


def test_update_keeps_the_graph_when_only_the_words_change(board):
    board.create("Team", "", [{"title": "a"}, {"title": "b"}], wires=[["b", "a"]])
    out = board.update("Team", description="only the brief changed")
    assert out["workers"] == 2 and out["order"] == ["b", "a"]


def test_list_and_delete(board):
    board.create("One", "", [{"title": "a"}])
    board.create("Two", "", [{"title": "b"}])
    assert [b["name"] for b in board.list()] == ["One", "Two"]
    assert board.delete("one") == {"deleted": 1}             # (found by part of its name)
    assert [b["name"] for b in board.list()] == ["Two"]
    with pytest.raises(BlueprintError, match="no blueprint"):
        board.show("Nonexistent")


def test_an_ambiguous_name_lists_the_candidates(board):
    board.create("Ship page", "", [{"title": "a"}])
    board.create("Ship game", "", [{"title": "b"}])
    with pytest.raises(BlueprintError, match="matches 2 blueprints"):
        board.show("Ship")


# ---------------------------------------------------------------- blocks and runs

def test_a_saved_team_can_be_a_block(board):
    inner = board.create("Scout", "", [{"title": "look"}])
    out = board.create("Outer", "", [{"title": "Scout team", "block": inner["id"]},
                                     {"title": "Build", "persona": "high_end_dev"}])
    assert out["workers"] == 2
    assert board.show("Outer")["workers"][0]["block"] == inner["id"]
    with pytest.raises(BlueprintError, match="no saved blueprint"):
        board.create("Bad", "", [{"title": "x", "block": 999}])


def test_runs_read_what_a_team_did(board):
    b = board.create("Ran", "", [{"title": "a"}])
    bps = core.Blueprints(core.default_path())
    rid = bps.add_run(b["id"], "do the thing")
    bps.finish_run(rid, "ok", "the team's answer", "", "sess-1", [])
    out = board.runs("Ran", 3)
    assert out[0]["status"] == "ok" and out[0]["answer"] == "the team's answer"
    assert out[0]["session"] == "sess-1" and out[0]["request"] == "do the thing"


# ---------------------------------------------------------------- the wiring around it

def test_the_harness_gives_worker_repls_the_workspace_store(cfg):
    from test_blueprint import harness_for
    h = harness_for(cfg, [])(lambda ev: None)
    assert h.tool_env["JEVH_BLUEPRINT_DB"] == str(cfg.workspace / "blueprint.db")


def test_the_skill_ships_with_the_feature():
    skill = parse_skill(ROOT / "skills" / "blueprint-teams" / "SKILL.md")
    assert skill is not None and skill.name == "blueprint-teams"
    assert "Blueprint" in skill.description
    assert "blueprint-teams" in load_roster([ROOT / "skills"])


def test_the_personas_that_compose_are_fenced_for_the_skill():
    from jevh.personas import load_personas
    ps = load_personas([ROOT / "personas"])
    for name in ("daily_assistant", "high_end_dev"):
        assert "blueprint" in ps[name].tools
        assert "blueprint-teams" in ps[name].skills_allowed


def test_a_worker_can_lead_a_team_it_is_given(board):
    out = board.create("Studio", "a game", [
        {"title": "Art", "persona": "daily_assistant", "desc": "the pictures"},
        {"title": "Code", "persona": "high_end_dev", "desc": "the game"},
        {"title": "Director", "persona": "high_end_dev", "desc": "make the game", "team": ["Art", "Code"]},
        {"title": "Ship", "desc": "publish it"}], wires=[["Director", "Ship"]])
    shown = board.show("Studio")
    lead = [w for w in shown["workers"] if w.get("lead")]
    assert [w["title"] for w in lead] == ["Director"] and lead[0]["team"] == ["Art", "Code"]
    assert {(w["from"], w["to"]) for w in shown["wires"]} == {("Art", "Director"), ("Code", "Director"), ("Director", "Ship")}
    assert out["order"][-2:] == ["Director", "Ship"]
    # a team with no wires given: only the team is wired (nothing is chained in the order listed)
    board.create("Duo", "", [{"title": "A"}, {"title": "B"}, {"title": "Boss", "team": ["A", "B"]}])
    assert {(w["from"], w["to"]) for w in board.show("Duo")["wires"]} == {("A", "Boss"), ("B", "Boss")}
    with pytest.raises(BlueprintError, match="not in this team"):
        board.create("Bad", "", [{"title": "Boss", "team": ["Ghost"]}])


def test_errors_say_what_would_have_worked(board, tmp_path):
    from jevh.calendar import Calendar, CalendarError
    from jevh.tools import comfy, project
    nodes = [{"id": "a", "title": "Writer"}, {"id": "b", "title": "Editor"}]
    with pytest.raises(BlueprintError, match="the workers are: 'Writer', 'Editor'"):
        tool._norm_wires([["Writer", "Nobody"]], nodes)
    with pytest.raises(BlueprintError, match="none saved yet"):
        tool._resolve_block("Missing", tool._bps())
    with pytest.raises(BlueprintError, match="no blueprint 99"):
        tool._bps().need(99)
    with pytest.raises(KeyError, match=r"its nodes are: 3 \(KSampler\)"):
        comfy.set({"3": {"class_type": "KSampler", "inputs": {}}}, {"9.seed": 1})
    with pytest.raises(NotADirectoryError, match="is not a folder"):
        project.open(str(tmp_path / "definitely" / "not" / "here"))
    cal = Calendar(tmp_path / "c.db")
    with pytest.raises(CalendarError, match="the calendar is empty"):
        cal.need(5)
    cal.add("x", "do it", "tomorrow")
    with pytest.raises(CalendarError, match=r"the tasks are: 1 "):
        cal.need(5)
    cal.close()
