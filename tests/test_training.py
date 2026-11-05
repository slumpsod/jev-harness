"""Training data (jevh/training.py): what is kept, what is masked, when judging runs, what an export holds."""
import json
import os
import time

from jevh import training
from jevh.decide import Answer, Response, noul
from jevh.jev import Jev
from jevh.orchestrator import Harness
from jevh.training import TrainingLog, judge, next_signal, scrub, stat_lines

from conftest import FakeSystemOne, ScriptedLLM, py


def resp(model="laya:x", **answers):
    return Response(model, {k: Answer(k, v["type"], v) for k, v in answers.items()}, latency_s=0.2)


def yes_no(p=0.9):
    return {"type": "noul", "noul": p, "confidence": p}


class Judge:
    """A strong model: answers every question yes, or fails as told."""
    model = "strong"

    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def chat(self, messages, **kw):
        self.calls.append(messages)
        if self.error:
            raise self.error

        class R:
            text = self.reply or json.dumps({"q": {"answer": "yes", "p": 0.8}, "wrong": {"answer": "yes", "p": 0.9}})
        return R()


def quiet(log, minutes=60):
    log._write("INSERT OR REPLACE INTO meta(k, v) VALUES ('last_activity', ?)", (time.time() - minutes * 60,))


def filled(tmp_path, n=1, step="route"):
    log = TrainingLog(tmp_path / "t.db")
    for i in range(n):
        log.decision(step, "jev", {"latest_request": f"request {i}"}, {"q": noul("Is it?")}, resp(q=yes_no(0.2)), "s1", i + 1, "p")
    quiet(log)
    return log


# -- what is masked ------------------------------------------------------------------------------
def test_keys_and_passwords_never_reach_the_file(tmp_path):
    log = TrainingLog(tmp_path / "t.db")
    state = {"page": "login password: hunter2hunter", "note": "token sk-abcdefghijklmnopqrstuvwx and Bearer abcdefghijklmnopqrstuvwxyz",
             "list": ["api_key=SECRETVALUE123"], "pic": "data:image/png;base64," + "A" * 400}
    log.decision("x", "jev", state, {"q": noul("Q")}, resp(q=yes_no()))
    log.close()
    raw = (tmp_path / "t.db").read_bytes() + ((tmp_path / "t.db-wal").read_bytes() if (tmp_path / "t.db-wal").exists() else b"")
    for secret in (b"hunter2hunter", b"sk-abcdefghijkl", b"abcdefghijklmnopqrstuvwxyz", b"SECRETVALUE123", b"AAAAAAAA"):
        assert secret not in raw


def test_a_state_stays_readable_json_when_a_value_is_masked(tmp_path):
    log = TrainingLog(tmp_path / "t.db")
    log.decision("x", "jev", {"a": 'password: ab"cd"ef'}, {"q": noul("Q")}, resp(q=yes_no()))
    row = log.db.execute("SELECT state FROM decisions").fetchone()
    assert "[KEY]" in json.loads(row["state"])["a"]


def test_export_masks_contact_details_and_names_but_not_numbers():
    text = ("Call Jeff Stolk 714-316-9316 at 4209 E 200 N Street or jeff@example.com; C:\\Users\\Jedidiah\\x; "
            "17 percent of 2,340 on 2026-11-03 is 397.8, v1.2.3")
    out = scrub(text, ["Stolk"])
    for gone in ("714-316-9316", "jeff@example.com", "Jedidiah", "Stolk", "4209"):
        assert gone not in out
    for kept in ("2,340", "2026-11-03", "397.8", "v1.2.3"):
        assert kept in out


# -- what the user said next ----------------------------------------------------------------------
def test_next_signal_reads_corrections_not_politeness():
    for said in ("No, that's wrong", "that's not what I asked", "you forgot the second file", "it still doesn't work", "try again"):
        assert next_signal("make a chart of my lifts", said) == "corrected", said
    for said in ("no problem, thanks", "no worries", "great, also add a title", "actually can you also do May", "thanks"):
        assert next_signal("make a chart of my lifts", said) == "", said


def test_next_signal_sees_the_same_request_again():
    assert next_signal("make a chart of my lifts for this month", "please make a chart of my lifts this month") == "repeated"
    assert next_signal("hi", "hi") == ""


# -- a turn -------------------------------------------------------------------------------------
def on(cfg, **more):
    cfg.raw = {**cfg.raw, "training": {"enabled": True, **more}}
    return cfg


def harness(cfg, replies, rules=None):
    llm = ScriptedLLM(replies)
    return Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: llm)


def test_off_by_default_keeps_nothing(cfg):
    assert cfg.raw["training"]["enabled"] is False
    h = harness(cfg, [py('final("hi")')])
    h.turn("hello")
    assert h.training is None and h.jev.on_decision is None
    assert not (cfg.workspace / "training.db").exists()


def test_turning_it_on_changes_no_answer(cfg, tmp_path):
    h = harness(on(cfg), [py('final("first")'), py('final("second")')])
    a = h.turn("hello there")
    assert a.answer == "first"
    assert h.turn("no, that's wrong").answer == "second"
    rows = h.training.db.execute("SELECT step, source, session, turn, state FROM decisions").fetchall()
    assert rows and {r["source"] for r in rows} == {"jev"} and {r["session"] for r in rows} == {h.session}
    assert "route" in {r["step"] for r in rows} and {r["turn"] for r in rows} == {1, 2}
    turns = h.training.db.execute("SELECT * FROM turns ORDER BY turn").fetchall()
    assert [t["stopped"] for t in turns] == ["final", "final"]
    assert turns[0]["signal"] == "corrected" and turns[0]["next_message"] == "no, that's wrong"
    assert turns[1]["next_message"] is None


def test_a_full_database_never_breaks_a_turn(cfg, monkeypatch):
    h = harness(on(cfg), [py('final("ok")')])

    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(h.training, "decision", boom)
    assert h.turn("hello").answer == "ok"


def test_the_workers_repl_is_told_where_to_keep_its_tools_decisions(cfg):
    h = harness(on(cfg), [])
    assert h.training is not None
    assert h.tool_env[training.ENV_DB] == str(h.training.path) and h.tool_env[training.ENV_SESSION] == h.session
    assert training.worker_env(None, "s") == {}


def test_a_tools_call_is_kept_once_only_where_the_harness_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(training, "_tool_log", None)
    monkeypatch.setenv(training.ENV_DB, str(tmp_path / "t.db"))
    monkeypatch.setenv(training.ENV_SESSION, "s")
    monkeypatch.setenv(training.ENV_TURN, "4")
    training.note_tool({"page": "text"}, {"_pick": noul("Which?")}, resp(_pick=yes_no()))
    log = TrainingLog(tmp_path / "t.db")
    row = log.db.execute("SELECT * FROM decisions").fetchone()
    assert (row["step"], row["source"], row["session"], row["turn"]) == ("tool:_pick", "tool", "s", 4)


def test_a_tool_never_fails_for_this(monkeypatch):
    monkeypatch.setenv(training.ENV_DB, "Z:\\no\\such\\place\\t.db" if os.name == "nt" else "/proc/no/such/t.db")
    monkeypatch.setattr(training, "_tool_log", None)
    training.note_tool({}, {"q": noul("Q")}, resp(q=yes_no()))


def test_a_state_too_big_to_be_useful_is_counted_and_left_out(tmp_path):
    log = TrainingLog(tmp_path / "t.db", {"max_state_chars": 100})
    assert log.decision("x", "jev", {"a": "y" * 500}, {"q": noul("Q")}, resp(q=yes_no())) is None
    assert log.stats()["too_big"] == 1 and log.stats()["per_step"] == {}


def test_past_its_size_the_oldest_rows_go(tmp_path):
    log = TrainingLog(tmp_path / "t.db", {"max_mb": 0.01})
    for i in range(300):
        log.decision("x", "jev", {"a": str(i) * 50}, {"q": noul("Q")}, resp(q=yes_no()))
    assert log.prune() > 0
    first = log.db.execute("SELECT MIN(id) FROM decisions").fetchone()[0]
    assert first > 1


# -- judging ------------------------------------------------------------------------------------
def test_judging_asks_a_fresh_prompt_and_keeps_both_answers(tmp_path):
    log = filled(tmp_path, 2)
    llm = Judge()
    done = judge(log, llm, {}, 10)
    assert done["judged"] == 2 and done["stopped"] == ""
    assert all(len(m) == 1 for m in llm.calls)   # no conversation goes along
    st = log.stats()["per_step"]["route"]
    assert st["judged"] == 2 and st["questions"] == 2 and st["same"] == 0   # the small model said no, the judge yes


def test_judging_waits_while_the_harness_is_in_use(tmp_path):
    log = filled(tmp_path)
    log.active()
    llm = Judge()
    done = judge(log, llm, {}, 10)
    assert not llm.calls and "used" in done["stopped"]


def test_judging_stops_as_soon_as_the_harness_needs_the_model(tmp_path):
    log = filled(tmp_path, 5)
    llm = Judge()
    real = llm.chat

    def then_busy(messages, **kw):
        out = real(messages, **kw)
        log.active()
        return out
    llm.chat = then_busy
    done = judge(log, llm, {}, 10)
    assert done["judged"] == 1 and len(llm.calls) == 1 and "used" in done["stopped"]


def test_judging_waits_for_a_busy_slot(tmp_path, monkeypatch):
    log = filled(tmp_path)
    monkeypatch.setattr(training, "slots_busy", lambda llm: True)
    llm = Judge()
    assert "working" in judge(log, llm, {}, 10)["stopped"] and not llm.calls


def test_an_unreadable_reply_is_unusable_and_not_asked_again(tmp_path):
    log = filled(tmp_path)
    llm = Judge(reply="I think so")
    assert judge(log, llm, {}, 10)["unusable"] == 1
    assert judge(log, llm, {}, 10)["judged"] == 0 and len(llm.calls) == 1
    assert log.stats()["per_step"]["route"]["unusable"] == 1


def test_a_model_that_is_down_ends_the_run_and_marks_nothing(tmp_path):
    from jevh.llm import LLMError
    log = filled(tmp_path, 6)
    llm = Judge(error=LLMError("connection refused"))
    done = judge(log, llm, {}, 10)
    assert "not answering" in done["stopped"] and len(llm.calls) == 3
    assert log.stats()["per_step"]["route"]["unusable"] == 0


def test_a_prompt_too_big_is_never_sent(tmp_path):
    log = filled(tmp_path)
    llm = Judge()
    assert judge(log, llm, {"judge": {"max_prompt_chars": 10}}, 10)["too_big"] == 1 and not llm.calls


def test_the_strong_models_own_answers_are_not_asked_again(tmp_path):
    log = TrainingLog(tmp_path / "t.db")
    log.decision("verify", "worker", {"a": 1}, {"q": noul("Q")}, resp("worker:strong", q=yes_no()))
    quiet(log)
    llm = Judge()
    assert judge(log, llm, {}, 10)["judged"] == 0 and not llm.calls


def test_each_decision_gets_its_turn_so_common_ones_dont_use_up_the_night(tmp_path):
    log = TrainingLog(tmp_path / "t.db")
    for i in range(50):
        log.decision("route", "jev", {"a": i}, {"q": noul("Q")}, resp(q=yes_no()))
    log.decision("rare", "jev", {"a": "x"}, {"q": noul("Q")}, resp(q=yes_no()))
    steps = [r["step"] for r in log.to_judge("strong", 4)]
    assert "rare" in steps[:2]


def test_the_same_question_twice_is_judged_once(tmp_path):
    log = TrainingLog(tmp_path / "t.db")
    for _ in range(3):
        log.decision("route", "jev", {"a": 1}, {"q": noul("Q")}, resp(q=yes_no()))
    assert len(log.to_judge("strong", 10)) == 1


def test_judging_reads_what_the_user_said_next(tmp_path):
    log = TrainingLog(tmp_path / "t.db")
    log.turn_start("s", 1, "make a chart")
    log.turn_end("s", 1, "p", "here it is", "final", 3)
    log.turn_start("s", 2, "the labels are wrong")
    quiet(log)
    assert judge(log, Judge(), {}, 10)["turns"] == 1
    row = log.db.execute("SELECT said_wrong, said_wrong_model FROM turns WHERE turn=1").fetchone()
    assert row["said_wrong"] == 0.9 and row["said_wrong_model"] == "strong"


def test_the_night_shift_keeps_to_its_hours_and_its_budget(cfg):
    on(cfg, judge={"auto": True, "hours": [1, 6], "per_night": 1})
    n = training.Nightly(cfg)
    assert n.tick(time.struct_time((2026, 11, 4, 12, 0, 0, 0, 0, 0))) is None
    assert not (cfg.workspace / "training.db").exists()
    n._day, n._done_today = "2026-11-04", 1
    assert n.tick(time.struct_time((2026, 11, 4, 2, 0, 0, 0, 0, 0))) is None


def test_the_night_shift_does_not_start_unless_asked(cfg, monkeypatch):
    started = []
    monkeypatch.setattr(training.threading, "Thread", lambda **k: started.append(k) or type("T", (), {"start": lambda s: None})())
    training.Nightly(on(cfg)).start()
    assert not started
    training.Nightly(on(cfg, judge={"auto": True})).start()
    assert started


# -- export -------------------------------------------------------------------------------------
def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_export_holds_only_rows_another_model_answered_unless_asked(tmp_path):
    log = filled(tmp_path, 2)
    judge(log, Judge(), {}, 1)
    out = tmp_path / "o.jsonl"
    got = log.export(out)
    assert got == {"written": 1, "no_label": 1}
    row = lines(out)[0]
    assert row["label"] == "judge" and row["answers"]["q"]["noul"] == 0.8 and row["own"]["q"]["noul"] == 0.2
    assert set(row) >= {"state", "questions", "answers", "step", "outcome"}
    assert log.export(out, labelled_only=False)["written"] == 2
    assert {r["label"] for r in lines(out)} == {"judge", "own"}


def test_a_workers_answer_is_already_a_label(tmp_path):
    log = TrainingLog(tmp_path / "t.db")
    log.decision("verify", "worker", {"a": 1}, {"q": noul("Q")}, resp("worker:strong", q=yes_no()))
    assert log.export(tmp_path / "o.jsonl")["written"] == 1
    assert lines(tmp_path / "o.jsonl")[0]["label"] == "worker"


def test_export_scrubs_unless_told_not_to_and_carries_how_the_turn_ended(tmp_path):
    from jevh.failures import FailureLog
    log = TrainingLog(tmp_path / "t.db")
    log.turn_start("s", 1, "add jeff@example.com")
    log.decision("verify", "worker", {"r": "add jeff@example.com"}, {"q": noul("Q")}, resp("worker:x", q=yes_no()), "s", 1)
    log.turn_end("s", 1, "p", "done", "final", 2)
    log.turn_start("s", 2, "no, that's wrong")
    FailureLog(tmp_path / "f.db").record(source="gate", kind="gate_bounce", summary="x", session="s", turn=1)
    out = tmp_path / "o.jsonl"
    log.export(out, failures_db=tmp_path / "f.db")
    row = lines(out)[0]
    assert "jeff@" not in json.dumps(row) and row["outcome"]["signal"] == "corrected"
    assert row["outcome"]["failures"] == ["gate_bounce"] and row["outcome"]["stopped"] == "final"
    log.export(out, private=True)
    assert "jeff@example.com" in lines(out)[0]["state"]["r"]


def test_stats_print(tmp_path):
    log = filled(tmp_path)
    judge(log, Judge(), {}, 10)
    assert any("route" in x and "0%" in x for x in stat_lines(log.stats()))


def test_it_runs_as_a_command_with_nothing_kept(cfg, capsys, monkeypatch):
    monkeypatch.setattr("jevh.config.load_config", lambda *a, **k: cfg)
    assert training.main(["stats"]) == 0
    assert "nothing kept" in capsys.readouterr().out
