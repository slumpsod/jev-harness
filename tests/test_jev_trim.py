"""Jev calls cut on 2026-11-17 (collaborator suggestions, the tool-guide gate), rounds of a big Choice sent in one request,
and no-Jev mode (jev.mode: none): the task's model answers the decisions that must be made, the worker picks its own skill
and memory from its prompt, and nothing asks the adapter. evals/bench/jev_trim.py measures them live."""
import json
import sys
import types

import pytest

from jevh import light
from jevh.decide import Answer, Response, SystemOneError, choice, noul
from jevh.jev import Jev
from jevh.llm import LLMResult
from jevh.orchestrator import Harness
from jevh.worker import build_system

from conftest import FakeSystemOne, ScriptedLLM, py


class Talker:
    """The task's model answering Jev's questions: `answer(questions) -> reply dict`; keeps what it was asked."""

    def __init__(self, answer):
        self.answer, self.asked, self.model = answer, [], "qwen-test"

    def chat(self, messages, cancel=None, body_extra=None):
        text = messages[0]["content"]
        self.asked.append(text)
        return LLMResult(text=json.dumps(self.answer(text)), model=self.model)


class NoAdapter:
    """A Jev adapter that must not be asked."""
    calls = 0

    def ask(self, state, questions, cancel=None):
        NoAdapter.calls += 1
        raise AssertionError(f"the adapter was asked: {list(questions)}")


def none_mode(cfg, checks="off"):
    cfg.jev = {**cfg.jev, "mode": "none", "light": {**(cfg.jev.get("light") or {}), "checks": checks}}
    return cfg


def test_no_jev_routes_only_what_must_be_answered_to_the_tasks_model():
    s = light.settings({"mode": "none", "light": {"checks": "off"}})
    assert light.no_jev(s) and light.worker_learns(s)
    assert light.route("route", s) == "worker" and light.route("worker_jev", s) == "worker"
    for step in ("skills", "memory", "tools", "mcp_rank", "collab", "tier", "interject", "verify", "compact", "route_fit"):
        assert light.route(step, s) == "off", step
    w = light.settings({"mode": "none", "light": {"checks": "worker"}})
    assert light.route("verify", w) == "worker" and light.route("progress", w) == "worker"
    assert light.route("compact", w) == "off" and light.route("skills", w) == "off"   # (never a check: the worker's own)


@pytest.mark.parametrize("batch,calls", [(1, 2), (0, 4)])
def test_a_big_choice_sends_its_rounds_in_one_request(cfg, batch, calls):
    cfg.limits["batch_rounds"] = batch
    fake = FakeSystemOne(lambda k, q, s: {"choice": "o37", "probabilities": {o: (0.9 if o == "o37" else 0.0)
                                                                            for o in q["criteria"]}})
    jev = Jev(cfg, fake)
    probs = jev.choice_probs("memory_rank", {"r": "x"}, "Which?", {f"o{i}": f"option {i}" for i in range(40)},
                             {"none": "none of these"})
    assert len(fake.calls) == calls and max(probs, key=probs.get) == "o37"
    if batch:
        assert len(fake.calls[0][1]) == 3   # three rounds, one request


def test_the_tool_gate_is_off_by_default_and_every_guide_goes_in(cfg):
    fake = FakeSystemOne()
    dec = Jev(cfg, fake).pick_tools("search the web for flights", {"web": "search", "browser": "pages"})
    assert dec.tools == ["web", "browser"] and not fake.calls
    cfg.limits["tool_gate"] = 1
    dec = Jev(cfg, fake).pick_tools("search the web for flights", {"web": "search", "browser": "pages"})
    assert dec.tools == [] and len(fake.calls) == 1   # (the fake says no to both)


def test_collaborator_suggestions_are_off_by_default(cfg):
    h = Harness(cfg, jev=Jev(cfg, FakeSystemOne()), llm_factory=lambda p: ScriptedLLM([py("final('ok')")]))
    h.turn("build me a landing page with a logo", force="high_end_dev")
    steps = [t["step"] for t in h.jev.trace]
    assert "collab" not in steps and "tools" not in steps and "skills" in steps
    cfg.limits["collab_suggest"] = 1
    h.turn("build me a landing page with a logo", force="high_end_dev")
    assert "collab" in [t["step"] for t in h.jev.trace]


def test_a_no_jev_turn_asks_the_tasks_model_who_answers_then_lets_the_worker_choose(cfg):
    none_mode(cfg)
    NoAdapter.calls = 0
    talker = Talker(lambda text: {"persona": {"answer": "high_end_dev", "p": 0.9}})
    seen = []

    class Spy(ScriptedLLM):
        def chat(self, messages):
            seen.append([dict(m) for m in messages])
            return super().chat(messages)

    h = Harness(cfg, jev=Jev(cfg, NoAdapter()),
                llm_factory=lambda p: Spy([py("print(sorted(ctx['skills']))"), py("final('ok')")] * 2))
    h.jev.check_llm = lambda: talker
    r = h.turn("write a python script that renames my photos by date")
    assert r.persona == "high_end_dev" and len(talker.asked) == 1 and NoAdapter.calls == 0
    system = seen[0][0]["content"]
    assert "## Skills you can use" in system and "print(ctx['skills']['<name>'])" in system
    listed = [line[2:].split(":")[0] for line in system.split("## Skills you can use", 1)[1].splitlines()
              if line.startswith("- ")]
    assert listed and len(listed) <= cfg.lim("tier_seats")
    assert listed[0] in json.dumps(seen[1])   # ctx['skills'] holds the text of every skill listed
    # a follow-up keeps its assistant without a call beside the worker's conversation
    r2 = h.turn("now make it skip files it already renamed")
    assert r2.persona == "high_end_dev" and len(talker.asked) == 1 and NoAdapter.calls == 0


def test_no_jev_keeps_the_memory_that_shares_words_with_the_request(cfg):
    none_mode(cfg)
    h = Harness(cfg, jev=Jev(cfg, NoAdapter()), llm_factory=lambda p: ScriptedLLM([py("final('ok')")] * 3))
    h.memory.append("high_end_dev", "my invoice numbers start at INV-2041", "noted", "s0")
    h.memory.append("high_end_dev", "what's the weather", "sunny", "s0")
    events = []
    h.on_event = lambda k, d: events.append((k, d))
    h.turn("make the next invoice number for me", force="high_end_dev")
    mem = next(d for k, d in events if k == "memory")["decision"]
    assert any("INV-2041" in c for c in mem.kept) and not any("weather" in c for c in mem.kept)


def test_the_tools_ask_the_tasks_model_through_the_harness_with_no_jev(monkeypatch):
    from jevh.tools import _pick
    sent = []

    def _call(name, state, questions):
        sent.append((name, questions))
        return {"model": "worker:qwen", "answers": {k: {"type": "choice", "choice": "b", "probabilities": {"a": .1, "b": .9}}
                                                     for k in questions}}
    monkeypatch.setenv("JEVH_TOOLS_JEV", "worker")
    monkeypatch.setitem(sys.modules, "__main__", types.SimpleNamespace(_call=_call))
    client, cap = _pick.client_from_env()
    assert cap == _pick.WORKER_CAP
    probs, _ = _pick.choose(client, {"page": "x"}, "Which?", {"a": "first", "b": "second"}, cap)
    assert max(probs, key=probs.get) == "b" and sent[0][0] == "jev"
    monkeypatch.setitem(sys.modules, "__main__", types.SimpleNamespace(_call=lambda *a: {"answers": {}}))
    with pytest.raises(SystemOneError, match="did not answer"):
        _pick.client_from_env()[0].ask({}, {"q": noul("?")})


def test_the_prompt_points_at_mcp_find_and_lists_skills_only_when_given(cfg):
    from jevh.personas import load_personas
    from jevh.skills import load_roster
    p = load_personas(cfg.personas_dirs)["high_end_dev"]
    roster = load_roster(cfg.skills_dirs)
    some = list(roster.values())[:2]
    s = build_system(p, [], {}, [], [], mcp_servers=["rea"], skill_index=some)
    assert 'mcp_find("what you need", server=None)' in s and all(f"- {k.name}: " in s for k in some)
    plain = build_system(p, [], {}, [], [])
    assert "mcp_find" not in plain and "## Skills you can use" not in plain
