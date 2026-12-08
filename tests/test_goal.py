"""/goal <request> (jevh/goal.py): a long task worked the S.W.T.E.I.M. way. The lead worker's task message carries the
method in place of the first-step nudge and its step limit is goal.max_steps; everything else (routing, memory, the gate)
sees the request without the command. Live: evals/bench/goal_swteim.py."""
from jevh import goal, interject
from jevh import orchestrator
from jevh.jev import Jev
from jevh.orchestrator import Harness
from jevh.worker import FIRST_STEP_NUDGE

from conftest import FakeSystemOne, ScriptedLLM, choice_ans, noul_ans


def rules(persona="daily_assistant"):
    def r(k, q, s):
        if k == "persona":
            return choice_ans(persona, 0.9, q["criteria"])
        if k in ("continues", "replies"):
            return noul_ans(0.05)
    return r


def harness(cfg, llm, monkeypatch, limits):
    real = orchestrator.Worker

    class Spy(real):   # what step limit the worker was given
        def __init__(self, persona, *a, **kw):
            limits.append(persona.max_steps)
            super().__init__(persona, *a, **kw)
    monkeypatch.setattr(orchestrator, "Worker", Spy)
    h = Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules())), llm_factory=lambda p: llm)
    h.learning = False
    return h


def test_parse():
    assert goal.parse("/goal build me a todo app") == (True, "build me a todo app")
    assert goal.parse("  /GOAL  multi\nline") == (True, "multi\nline")
    assert goal.parse("/goals are nice") == (False, "/goals are nice")
    assert goal.parse("my goal is x") == (False, "my goal is x")


def test_method_wording():
    m = goal.method(200)
    assert "Start With The End In Mind" in m and "200 steps" in m and "ask_user()" in m and "GOAL.md" in m
    quiet = goal.method(150, clarify=False)
    assert "ask_user()" not in quiet and "assumption" in quiet
    # v2 is the default (2026-10-27); v1, the first wording, is kept as an option
    assert "rough version of the whole deliverable" in m and m == goal.method(200, version="v2")
    v1 = goal.method(200, version="v1")
    assert "Start With The End In Mind" in v1 and "rough version" not in v1
    assert goal.method(200, version="nope") == m
    assert goal.settings({})["method"] == "v2" and goal.settings({"goal": {"method": "v1"}})["method"] == "v1"


def test_a_goal_turn_gets_the_method_and_the_long_step_limit(cfg, monkeypatch):
    llm = ScriptedLLM(["Done: the app is built."])
    limits: list[int] = []
    events = []
    h = harness(cfg, llm, monkeypatch, limits)
    h.on_event = lambda k, d: events.append(k)
    r = h.turn("/goal build me a todo app")
    task = llm.seen[0][-1]["content"]
    assert task.startswith("build me a todo app") and "Start With The End In Mind" in task
    assert "rough version of the whole deliverable" in task   # (v2, the default wording)
    assert FIRST_STEP_NUDGE not in task
    assert limits == [goal.settings(cfg.raw)["max_steps"]] and "goal" in events
    # memory and the turn record keep the request, not the command
    assert h.memory.session_turns(h.session, 1)[-1].user == "build me a todo app"
    assert h.turns_seen[h.turn_no]["request"] == "build me a todo app" and r.answer


def test_a_plain_turn_is_unchanged(cfg, monkeypatch):
    llm = ScriptedLLM(["Here you go."])
    limits: list[int] = []
    h = harness(cfg, llm, monkeypatch, limits)
    h.turn("build me a todo app")
    task = llm.seen[0][-1]["content"]
    assert "Start With The End In Mind" not in task
    assert len(limits) == 1 and limits[0] != goal.settings(cfg.raw)["max_steps"]   # the persona's own limit, not the goal's


def test_the_goal_lasts_one_turn_and_settings_apply(cfg, monkeypatch):
    cfg.raw["goal"] = {"max_steps": 120, "clarify": False}
    llm = ScriptedLLM(["Built.", "Sure."])
    limits: list[int] = []
    h = harness(cfg, llm, monkeypatch, limits)
    h.turn("/goal build it")
    h.turn("thanks, and what time is it?")
    # the goal's limit on its turn only; the next turn is back on the persona's own (80 or 300, whichever it ships)
    assert limits[0] == 120 and len(limits) == 2 and limits[1] != 120
    assert "ask_user()" not in llm.seen[0][-1]["content"] and "120 steps" in llm.seen[0][-1]["content"]
    assert "Start With The End In Mind" not in llm.seen[1][-1]["content"]


def test_watch_reminds_about_goal_md_then_the_deliverable(tmp_path):
    work, task = tmp_path / "work", tmp_path / "task"
    work.mkdir(), task.mkdir()
    (task / "target.png").write_bytes(b"x")    # an input the request names: it exists, so it is not the deliverable
    w = goal.Watch(work, f"Here is {task.as_posix()}/target.png. Redraw it as {task.as_posix()}/out.svg.",
                   goal_by=4, deliver_by=4, every=6, most=2)
    assert w.named == [task / "out.svg"]
    assert [bool(w(s)) for s in (1, 2, 3)] == [False] * 3
    assert "no GOAL.md" in w(4) and not w(5)
    assert "no GOAL.md" in w(10) and not w(16)        # every 6 steps, at most twice
    (work / "GOAL.md").write_text("# the end")
    assert not w(17) and not w(20)                     # GOAL.md seen at 17: the deliverable is due 4 steps later
    note = w(21)
    assert "out.svg" in note and "rough version" in note
    (task / "out.svg").write_text("<svg/>")
    assert not w(27) and not w(40)


def test_watch_takes_the_deliverable_from_goal_md_when_the_request_names_none(tmp_path):
    w = goal.Watch(tmp_path, "make me a budget app", goal_by=2, deliver_by=1)
    assert w.named == [] and not w(1)
    assert "no GOAL.md" in w(2)
    (tmp_path / "GOAL.md").write_text("# Budget\n\nDeliverable: `app/budget.py` (run it with python)\nSee GOAL.md.\n")
    assert not w(3)
    assert "app/budget.py" in w(4)
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "budget.py").write_text("print(1)")
    assert not w(10)
    # nothing that looks like a deliverable: no second reminder at all
    v = goal.Watch(tmp_path / "x", "what's the weather?", goal_by=1)
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "GOAL.md").write_text("the answer, in words")
    assert not any(v(s) for s in range(1, 30))


def test_a_goal_turn_with_remind_on_tells_the_worker(cfg, monkeypatch, tmp_path):
    from conftest import py
    cfg.raw["goal"] = {"remind": True, "goal_by": 2, "deliver_by": 1, "method": "v2"}
    out = (tmp_path / "out.txt").as_posix()
    llm = ScriptedLLM([py("print('looking')"), py("print('looking more')"), py("open('GOAL.md','w').write('# end')"),
                       py("print('still not saved')"), py(f"open({out!r},'w').write('done')"), "Done."])
    h = harness(cfg, llm, monkeypatch, [])
    h.turn(f"/goal write the report to {out}")
    said = [str(m.get("content")) for m in llm.seen[-1] if m["role"] in ("tool", "user")]
    assert any("no GOAL.md" in s for s in said)
    assert any("nothing is saved at" in s and "out.txt" in s for s in said)
    assert "rough version of the whole deliverable" in llm.seen[0][-1]["content"]   # (v2's wording)


def test_remind_is_off_by_default(cfg, monkeypatch):
    from conftest import py
    llm = ScriptedLLM([py("print(1)")] * 6 + ["Done."])
    h = harness(cfg, llm, monkeypatch, [])
    h.turn("/goal write C:/nowhere/out.txt")
    assert not any("Harness note (/goal)" in str(m.get("content")) for m in llm.seen[-1])


def test_sent_while_a_task_runs_it_is_queued_with_its_command():
    assert interject.parse("/goal port the game to 3D") == ("separate", "/goal port the game to 3D")
    assert interject.parse("/queue later") == ("separate", "later")
