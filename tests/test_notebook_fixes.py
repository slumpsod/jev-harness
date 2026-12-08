"""The 2026-11-02 pass over the notebook and flag #20: files named by full path reach the artifact store, a checkpoint
survives a power cut, Jev's prompts stop growing with the session, a big MCP catalog asks first, the worker decides what to
learn in light mode, and say() can send files. evals/bench/notebook_fixes.py is the live bench."""
import json
import os
import threading
from pathlib import Path

import pytest

from jevh import light
from jevh.bus import Task
from jevh.config import load_config
from jevh.jev import Jev
from jevh.learn import Learner
from jevh.llm import LLMResult
from jevh.repl import server as repl

from conftest import FakeSystemOne


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(repl, "ARTIFACTS", (tmp_path / "artifacts").resolve())
    return repl.ARTIFACTS


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setenv("JEVH_NO_LOCAL_CONFIG", "1")
    return load_config()


# ---------------------------------------------------------------- flag #20: the artifact store
def test_a_file_named_by_full_path_lands_in_the_store(tmp_path, store):
    elsewhere = tmp_path / "Downloads" / "reel.mp4"
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(b"video")
    got = Path(repl._resolve_artifact(str(elsewhere)))
    assert got.parent == store and got.read_bytes() == b"video" and elsewhere.exists()


def test_the_store_keeps_two_files_of_one_name_and_doesnt_repeat_one(tmp_path, store):
    a, b = tmp_path / "cap" / "shot.png", tmp_path / "cap2" / "shot.png"
    a.parent.mkdir(), b.parent.mkdir()
    a.write_bytes(b"first"), b.write_bytes(b"second!")
    one, two, again = (Path(repl._resolve_artifact(str(p))) for p in (a, b, a))
    assert one.read_bytes() == b"first" and two.read_bytes() == b"second!" and one != two
    assert two.name == "shot-2.png" and again == one and len(list(store.iterdir())) == 2


def test_a_file_already_in_the_store_and_a_missing_one_are_left_alone(tmp_path, store):
    store.mkdir()
    (store / "x.txt").write_text("x")
    assert Path(repl._resolve_artifact(str(store / "x.txt"))) == store / "x.txt"
    gone = str(tmp_path / "gone.txt")
    assert repl._resolve_artifact(gone) == gone and list(store.iterdir()) == [store / "x.txt"]


def test_a_page_with_local_links_stays_beside_them_and_the_panel_gets_a_copy(tmp_path, store):
    site = tmp_path / "site"
    site.mkdir()
    (site / "style.css").write_text("a{}")
    page = site / "index.html"
    page.write_text('<link rel="stylesheet" href="style.css"><a href="https://x.example">x</a>', encoding="utf-8")
    assert Path(repl._resolve_artifact(str(page))) == page and (store / "index.html").is_file()
    alone = site / "alone.html"
    alone.write_text('<a href="https://x.example" id="a">x</a><a href="#top">top</a>', encoding="utf-8")
    assert Path(repl._resolve_artifact(str(alone))).parent == store


def test_a_checkpoint_keeps_its_files_for_a_session_opened_again(tmp_path):
    from jevh.review import session_tasks
    d = tmp_path / "sessions" / "s1" / "u1t1-daily_assistant"
    d.mkdir(parents=True)
    (d / "checkpoint.json").write_text(json.dumps(
        {"persona": "daily_assistant", "task_text": "make it", "messages": [], "step": 2, "finished": True,
         "stopped": "final", "artifacts": ["C:/a/b.png"]}), encoding="utf-8")
    assert session_tasks(tmp_path, "s1")[0]["artifacts"] == ["C:/a/b.png"]


def test_a_checkpoint_is_on_disk_before_it_replaces_the_last_one(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from jevh.worker import Worker
    synced = []
    real = os.fsync
    monkeypatch.setattr("jevh.worker.os.fsync", lambda fd: (synced.append(fd), real(fd)))
    w = Worker.__new__(Worker)
    w.checkpoint = tmp_path / "checkpoint.json"
    w.persona = SimpleNamespace(name="p")
    w._snapshot = lambda: None
    w._render_log = lambda: ""
    w._task_text, w._task_idx, w._entries, w._dropped, w._seq, w._turns, w._earlier = "t", 0, [], 0, 0, [], ""
    w.workdir, w._handed = tmp_path, ["a.txt"]
    w._save([{"role": "user", "content": "hi"}], 1, True, "final")
    assert synced and json.loads(w.checkpoint.read_text(encoding="utf-8"))["artifacts"] == ["a.txt"]


# ---------------------------------------------------------------- the false "missing file" warning
def _html_problems(tmp_path, html):
    from jevh.verify import Verifier
    p = tmp_path / "page.html"
    p.write_text(html, encoding="utf-8")
    v = Verifier.__new__(Verifier)
    v.settings = {}          # (no __init__: the defaults, as with no `verify:` block in the config)
    return [x for x in Verifier._file(v, p) if "links to files" in x]


def test_a_link_a_script_builds_is_not_a_missing_file(tmp_path):
    page = """<html><body><div id=a></div><script>
    a.innerHTML = `<a href="${esc(m.url)}">x</a><img src="${p.chd}">` + '<a href="{{link}}">';
    </script></body></html>"""
    assert _html_problems(tmp_path, page) == []


def test_a_real_missing_file_still_is_even_as_a_scripts_source(tmp_path):
    page = '<html><head><script src="vendor/three.min.js"></script></head><body><img src="logo.png"></body></html>'
    found = _html_problems(tmp_path, page)
    assert found and "vendor/three.min.js" in found[0] and "logo.png" in found[0]


# ---------------------------------------------------------------- notebook #18: Jev's calls before the worker
def test_jev_sees_only_the_last_turns_of_a_long_session():
    t = Task(1, None, "user", "p", "and now?", history=[(f"u{i}", f"a{i}") for i in range(8)], jev_turns=2)
    assert "u6" in t.jev_text and "u7" in t.jev_text and "u5" not in t.jev_text and t.jev_text.endswith("and now?")
    t.jev_turns = 0
    assert "u0" in t.jev_text    # (0: all of them, the old way)


CATALOG = {f"rea.tool_{i}": f"does thing {i}" for i in range(60)} | {"mail.send": "send", "mail.read": "read"}
ABOUT = {"rea": "reverse-engineering tools", "mail": "reads and sends mail"}


def test_a_big_catalog_asks_about_its_servers_and_stops_there(cfg):
    fake = FakeSystemOne()
    jev = Jev(cfg, fake)
    dec = jev.pick_tools("what is 2+2", {}, CATALOG, ABOUT)
    assert [t["step"] for t in jev.trace] == ["mcp_server"] and dec.mcp == []
    assert "reverse-engineering tools" in str(fake.calls[0][1])


def test_a_server_that_could_help_gets_only_its_own_tools_ranked(cfg):
    seen = []
    jev = Jev(cfg, FakeSystemOne())
    jev.choice_probs = lambda step, state, q, options, extra=None: (seen.extend(options), {"none_of_these": 1.0})[1]
    jev._mcp_servers = lambda request, state, mcp, about: ({k: d for k, d in mcp.items() if k.startswith("mail.")}, [])
    jev.pick_tools("read my mail", {}, CATALOG, ABOUT)
    assert sorted(seen) == ["mail.read", "mail.send"]


def test_naming_a_server_keeps_it_without_asking_and_the_gate_can_be_turned_off(cfg):
    jev = Jev(cfg, FakeSystemOne())
    calls = []
    real = jev._ask
    jev._ask = lambda step, state, qs: (calls.append((step, list(qs))), real(step, state, qs))[1]
    kept, named = jev._mcp_servers("using REA mod this game", {"latest_request": "x"},
                                   {k: d for k, d in CATALOG.items() if "rea." in k}, ABOUT)
    assert len(kept) == 60 and named == ["rea"] and not calls
    cfg.limits = {**cfg.limits, "mcp_gate": 0}
    jev.choice_probs = lambda step, state, q, options, extra=None: {"none_of_these": 1.0}
    jev.pick_tools("what is 2+2", {}, CATALOG, ABOUT)
    assert not any(step == "mcp_server" for step, _ in calls)


def test_a_server_nothing_describes_is_ranked_as_before(cfg):
    jev = Jev(cfg, FakeSystemOne())
    kept, _ = jev._mcp_servers("what is 2+2", {"latest_request": "x"}, CATALOG, {"mail": "reads and sends mail"})
    assert len([k for k in kept if k.startswith("rea.")]) == 60 and not [k for k in kept if k.startswith("mail.")]
    jev.choice_probs = lambda step, state, q, options, extra=None: {"none_of_these": 1.0}
    jev.trace.clear()
    jev.pick_tools("what is 2+2", {}, CATALOG)      # (no descriptions at all: no question)
    assert "mcp_server" not in [t["step"] for t in jev.trace]


def test_a_server_named_in_the_request_gets_its_best_tools_even_if_jev_turns_them_down(cfg):
    jev = Jev(cfg, FakeSystemOne())   # (the fake says no to every fit)
    jev.choice_probs = lambda step, state, q, options, extra=None: {"rea.tool_1": 0.6, "rea.tool_2": 0.3, "none_of_these": 0.1}
    dec = jev.pick_tools("using REA mod this game", {}, {k: d for k, d in CATALOG.items() if "rea." in k}, ABOUT)
    assert dec.mcp == ["rea.tool_1", "rea.tool_2"]


def test_a_small_catalog_is_ranked_as_before(cfg):
    jev = Jev(cfg, FakeSystemOne())
    jev.pick_tools("read my mail", {}, {"mail.send": "send", "mail.read": "read"})
    assert "mcp_server" not in [t["step"] for t in jev.trace]


# ---------------------------------------------------------------- learning: the worker says in its final()
def test_the_worker_learns_in_light_mode_whatever_the_checks_say():
    off = light.settings({"mode": "light", "light": {"checks": "off"}})
    assert light.worker_learns(off) and light.route("learn_skill", off) == "off"
    assert not light.worker_learns(light.settings({"mode": "light", "light": {"checks": "off", "learning": "checks"}}))
    assert not light.worker_learns(light.settings({"mode": "full"}))


class Writer:
    def __init__(self, answers=()):
        self.answers, self.seen, self.model = list(answers), [], "qwen-test"

    def chat(self, messages, cancel=None):
        self.seen.append(messages)
        return LLMResult(text=self.answers.pop(0), model=self.model)


TRANSCRIPT = [{"role": "system", "content": "s"}, {"role": "user", "content": "deploy"},
              {"role": "assistant", "content": "```python\nproject.sh('npm run build')\n```"},
              {"role": "user", "content": "Output:\nError: VITE_API_URL is not defined"}]
GUIDE = "---\nname: fix-the-build\ndescription: how\n---\n\n# Steps\n1. set VITE_API_URL\n"


@pytest.fixture
def learner(cfg, tmp_path):
    from jevh.memory import Memory
    cfg.jev = {**cfg.jev, "mode": "light", "light": {"checks": "off"}}
    fake = FakeSystemOne()
    lr = Learner(Jev(cfg, fake), Memory(tmp_path / "mem"), tmp_path / "skills", cfg.t)
    lr.fake = fake
    return lr


def test_a_worker_that_says_worth_a_skill_gets_one_written_and_nobody_is_asked(learner):
    writer = Writer([GUIDE])
    out = learner.after_turn("p", "deploy the shop", "Deployed.", TRANSCRIPT, 5, [], writer, "s1", True)
    assert out.skill_action == "created" and Path(out.skill).is_file() and not learner.fake.calls
    assert "draft: true" in Path(out.skill).read_text(encoding="utf-8") and len(writer.seen) == 1


def test_a_worker_that_doesnt_costs_no_call_at_all(learner):
    writer = Writer()
    out = learner.after_turn("p", "deploy the shop", "Deployed.", TRANSCRIPT, 5, [], writer, "s1", False)
    assert out.skill is None and not out.facts and not writer.seen and not learner.fake.calls


def test_a_short_task_gets_no_skill_even_if_the_worker_says_so(learner):
    writer = Writer([GUIDE])
    assert learner.after_turn("p", "x", "y", TRANSCRIPT, 2, [], writer, "s1", True).skill is None and not writer.seen


def test_without_the_workers_say_jev_decides_as_before(cfg, tmp_path):
    from jevh.memory import Memory
    fake = FakeSystemOne()
    lr = Learner(Jev(cfg, fake), Memory(tmp_path / "mem"), tmp_path / "skills", cfg.t)
    lr.after_turn("p", "deploy", "Deployed.", TRANSCRIPT, 5, [], Writer(), "s1")
    assert len(fake.calls) == 2    # (learn_fact, learn_skill)


def test_final_carries_what_the_worker_said(store):
    from jevh.worker import FINAL_KEYS, FINAL_TOOL, final_params
    repl.final("done", worth_a_skill=True)
    assert repl._FINAL["worth_a_skill"] is True
    repl.final("done", worth_a_skill="false")    # (as a model may write it)
    assert repl._FINAL["worth_a_skill"] is False
    repl.final("done")
    assert repl._FINAL["worth_a_skill"] is False
    assert "worth_a_skill" in FINAL_TOOL["function"]["parameters"]["properties"] and "worth_a_skill" in FINAL_KEYS
    assert final_params({"answer": "x", "worth_a_skill": True}) == {"answer": "x", "worth_a_skill": True}


def test_a_new_turn_drops_a_learning_question(cfg):
    cfg.jev = {**cfg.jev, "mode": "light", "light": {"checks": "worker"}}
    from jevh.decide import noul
    from jevh.llm import Cancelled
    jev = Jev(cfg, FakeSystemOne())
    flag = threading.Event()
    seen = []

    class Talker:
        model = "qwen-test"

        def chat(self, messages, cancel=None, body_extra=None):
            seen.append(cancel)
            return LLMResult(text=json.dumps({"fact": {"answer": "no", "p": 0.1}}), model=self.model)
    jev.check_llm, jev.cancel_for = Talker, (lambda: flag)
    jev._ask("learn_fact", {"user_message": "x"}, {"fact": noul("?")})
    assert seen[0] is flag
    flag.set()
    with pytest.raises(Cancelled):
        jev._ask("learn_fact", {"user_message": "x"}, {"fact": noul("?")})


# ---------------------------------------------------------------- notebook #19: files in the middle of a task
def test_say_sends_files_into_the_chat_and_says_what_it_could_not(tmp_path, store, monkeypatch):
    sent = []
    monkeypatch.setattr(repl, "_call", lambda name, *a, **k: sent.append((name, a)))
    f = tmp_path / "song.mp3"
    f.write_bytes(b"mp3")
    assert "1 file" in repl.say("first one done", files=[str(f)])
    name, (text, paths) = sent[-1]
    assert name == "say" and text == "first one done" and Path(paths[0]).parent == store
    assert "no such file" in repl.say("and this", files=str(tmp_path / "gone.wav")) and sent[-1][1][1] == []
    assert repl.say("just words") == "(told the user)" and sent[-1][1] == ("just words", [])


def test_a_said_file_goes_out_as_an_event_and_into_what_the_turn_remembers(tmp_path):
    from jevh.orchestrator import Harness
    h = Harness.__new__(Harness)
    events = []
    h._told, h.on_event = [], lambda k, d: events.append((k, d))
    h._ilock, h._shown, h._update_waits = threading.Lock(), {}, []
    h._say(Task(1, None, "user", "p", "t"), type("P", (), {"name": "p"})(), "here", [str(tmp_path / "a.mp3")])
    assert events[0][1]["files"] == [str(tmp_path / "a.mp3")] and "a.mp3" in h._told[0]
    h._say(Task(1, None, "user", "p", "t"), type("P", (), {"name": "p"})(), "", [])
    assert len(events) == 1


def test_the_dashboard_plays_audio_and_shows_said_files():
    page = (Path(__file__).parent.parent / "jevh" / "web" / "static" / "index.html").read_text(encoding="utf-8")
    assert '<audio src=' in page and "toldfiles" in page and "files: d.files" in page
