"""enhance (jevh/enhance.py): when the toggle is on, the task's model takes one look at the message before the
worker starts - clear messages reach it untouched, a vague one is rewritten from what the conversation already says,
and a request that could be two different things is asked about first. Only the worker's request changes: history,
memory, the turn record and the final() gate keep what the user typed. A `*` before a message skips the look, and the
enhancer's own failure never blocks a turn."""

import threading
import time

from jevh import enhance, settings as user_settings
from jevh.enhance import enhance as model_look
from jevh.jev import Jev
from jevh.llm import LLMError, LLMResult
from jevh.orchestrator import Harness

from conftest import FakeSystemOne, ScriptedLLM, choice_ans, noul_ans, py


def rules(persona="daily_assistant"):
    def r(k, q, s):
        if k == "persona":
            return choice_ans(persona, 0.9, q["criteria"])
        if k in ("continues", "replies"):
            return noul_ans(0.05)
    return r


def harness(cfg, llm, events=None, on=True):
    if on:
        cfg.raw = {**cfg.raw, "enhance": {"enabled": True, "max_tokens": 120}}
    h = Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules())), llm_factory=lambda p: llm,
                on_event=(lambda k, d: events.append((k, d))) if events is not None else None)
    h.learning = False
    return h


def ask_json(action="pass", text="", why="", questions=None):
    import json
    return json.dumps({"action": action, "text": text, "why": why, "questions": questions or []})


# -- the module's own rules ----------------------------------------------------------------------------

def test_the_toggle_and_the_shortcuts():
    assert enhance.settings({}) == {"enabled": False, "max_tokens": enhance.DEFAULTS["max_tokens"]}
    assert enhance.settings({"enhance": {"enabled": True}})["enabled"] is True
    assert enhance.skip_prefix("* build me an app") == (True, "build me an app")
    assert enhance.skip_prefix("  *   build me an app") == (True, "  build me an app")
    assert enhance.skip_prefix("build me an app") == (False, "build me an app")
    assert enhance.stands_down("/goal build it") == "a command" and enhance.stands_down("  ") == "empty"
    assert enhance.stands_down("hello") == ""   # a short reply is the model's call, not a rule's


def test_a_bad_reply_or_a_lost_number_falls_back_to_pass():
    assert enhance.parse_reply("thinking out loud, no JSON")["action"] == "pass"
    assert enhance.parse_reply('{"action": "improve"}')["action"] == "pass"
    assert enhance.parse_reply('{"action": "ask", "questions": []}')["action"] == "pass"
    got = enhance.parse_reply('{"action": "ask", "questions": [{"q": "Which format?", "options": ["md", "csv"]}, '
                              '{"q": "Where?", "options": []}, {"no": 1}]}')
    assert [q["q"] for q in got["questions"]] == ["Which format?", "Where?"]
    assert enhance.usable("write the 2.5 mm fitting", "write the fitting") == (False, "the rewrite dropped 2.5")
    assert enhance.usable("write the 2.5 mm fitting", "the 2.5 mm fitting as a printable table, saved to out.md")[0]


def test_the_model_being_down_is_a_pass():
    class Dead:
        def chat(self, messages, **kw):
            raise LLMError("no server")
        model, base_url = "dead", "http://127.0.0.1:1234/v1"

    out = model_look(Dead(), "make it work", "", [], None)
    assert out["action"] == "pass" and "no server" in out["why"]


def test_a_side_question_is_asked_the_way_light_jev_asks_one():
    class Talker(ScriptedLLM):
        base_url = "http://127.0.0.1:1234/v1"   # a local server: thinking off for this call (jevh/light.py)

        def chat(self, messages, cancel=None, body_extra=None):
            self.seen.append([dict(m) for m in messages])
            self.bodies = getattr(self, "bodies", []) + [body_extra]
            return LLMResult(text=ask_json("pass"), model=self.name)

    t = Talker([])
    out = model_look(t, "hello", "User: build the app\nAssistant: built it", ["the app was Markdown"], None,
                     s=enhance.settings(None), cancel=None)
    assert out["action"] == "pass"
    assert t.bodies[0] == {"max_tokens": 700, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False}}
    sent = t.seen[0][-1]["content"]
    assert "The message:\n\nhello" in sent and "build the app" in sent and "the app was Markdown" in sent

    hosted = Talker([])
    hosted.base_url = "https://api.deepseek.com"
    model_look(hosted, "hello", "", [], None, s=enhance.settings(None))
    assert "chat_template_kwargs" not in hosted.bodies[0]   # (a hosted API: nothing unknown sent)


def test_the_answers_join_as_the_users_own_words():
    text = enhance.joined("fix it", [("Which file?", "app.py")], "")
    assert text.startswith("fix it") and "fix it" in text and "app.py" in text
    assert enhance.joined("fix it", [], "") == "fix it"


# -- a turn with the enhancer looking -------------------------------------------------------------

def test_a_clear_message_reaches_the_worker_unchanged(cfg):
    llm = ScriptedLLM([ask_json("pass"), "Done."])
    events = []
    h = harness(cfg, llm, events)
    r = h.turn("write me a haiku about rain")
    assert r.answer == "Done." and len(llm.seen) == 2
    assert llm.seen[1][-1]["content"].startswith("write me a haiku about rain")
    assert not any(k == "enhanced" for k, _ in events)


def test_a_rewrite_reaches_the_worker_while_the_turn_keeps_the_users_words(cfg):
    llm = ScriptedLLM([ask_json("rewrite", "Make a one-page notes app (Markdown, saved to notes_app.html: open it, "
                                "type a note, reload, the note is still there - the app the user asked for on Thursday)",
                                "the turn about the app"), "Done."])
    events = []
    h = harness(cfg, llm, events)
    r = h.turn("make one more time")
    task = llm.seen[1][-1]["content"]
    assert task.startswith("Make a one-page notes app") and "notes_app.html" in task
    assert "make one more time" not in task
    # history, memory and the turn record keep what the user typed
    assert h.memory.session_turns(h.session, 1)[-1].user == "make one more time"
    assert h.turns_seen[h.turn_no]["request"] == "make one more time"
    assert r.tasks[0].text == "make one more time" and r.tasks[0].enhanced.startswith("Make a one-page notes app")
    shown = [d for k, d in events if k == "enhanced"]
    assert shown and shown[0]["original"] == "make one more time" and shown[0]["action"] == "rewrite"


def test_a_number_the_user_gave_is_never_dropped(cfg):
    llm = ScriptedLLM([ask_json("rewrite", "write the report to out.md"), "Done."])
    h = harness(cfg, llm)
    h.turn("write the 2 weekly reports")
    assert llm.seen[1][-1]["content"].startswith("write the 2 weekly reports")   # (the rewrite lost the 2: passed)


def test_a_star_skips_the_look_and_the_star_goes(cfg):
    llm = ScriptedLLM(["Done."])
    h = harness(cfg, llm)
    h.turn("* write me a haiku about rain")
    assert len(llm.seen) == 1 and llm.seen[0][-1]["content"].startswith("write me a haiku about rain")


def _last_request(llm):   # what the worker was told to do
    return llm.seen[-1][-1]["content"]


def test_a_command_and_a_running_task_are_never_enhanced(cfg):
    llm = ScriptedLLM([py("final('built')"), "Done."])
    h = harness(cfg, llm)
    h.turn("/goal build it")
    assert _last_request(llm).startswith("build it") and "Start With The End In Mind" in _last_request(llm)
    assert len(llm.seen) == 2   # (one for the worker's step, one for final(): no look was taken)


def test_an_enhancer_that_fails_never_blocks_the_turn(cfg):
    class Flaky(ScriptedLLM):
        def chat(self, messages, **kw):
            if not getattr(self, "_n", 0):
                self._n = 1
                raise LLMError("the model went away")
            self.seen.append([dict(m) for m in messages])
            return LLMResult(text="Done.", model=self.name)

    llm = Flaky(["unused", "unused"])
    h = harness(cfg, llm)
    r = h.turn("write me a haiku about rain")
    assert r.answer == "Done."
    assert llm.seen[-1][-1]["content"].startswith("write me a haiku about rain")


def test_a_vague_request_is_asked_about_before_the_worker_starts(cfg):
    llm = ScriptedLLM([ask_json("ask", "", "two different things",
                                [{"q": "Which format?", "options": ["Markdown", "CSV"]}]), py("final('done')"), ""])
    events = []
    h = harness(cfg, llm, events)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", h.turn("write the export")))
    t.start()
    deadline = time.time() + 15
    while not h.pending_questions() and time.time() < deadline:
        time.sleep(0.05)
    q = h.pending_questions()[0]
    assert q["question"] == "Which format?" and q["options"] == ["Markdown", "CSV"]
    h.answer(q["id"], "Markdown")
    t.join(15)
    assert not t.is_alive()
    request = None
    for msgs in llm.seen:
        for m in msgs:
            if m["role"] == "user" and "What the user answered when asked" in m["content"]:
                request = m["content"]
    assert request and "write the export" in request and "Markdown" in request
    assert h.memory.session_turns(h.session, 1)[-1].user == "write the export"
    assert any(k == "question" for k, _ in events) and any(k == "enhanced" for k, _ in events)


def test_a_stop_during_the_ask_ends_the_turn_as_a_stop(cfg):
    llm = ScriptedLLM([ask_json("ask", "", "", [{"q": "Which format?", "options": ["Markdown", "CSV"]}])])
    h = harness(cfg, llm)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("r", h.turn("write the export")))
    t.start()
    deadline = time.time() + 15
    while not h.pending_questions() and time.time() < deadline:
        time.sleep(0.05)
    assert h.cancel() is True
    t.join(15)
    r = box["r"]
    assert r.cancelled and len(llm.seen) == 1   # (the worker never started)


# -- the toggle -----------------------------------------------------------------------------

def test_it_is_off_by_default(cfg):
    assert enhance.settings(cfg.raw)["enabled"] is False
    llm = ScriptedLLM(["Done."])
    h = harness(cfg, llm, on=False)
    h.turn("make one more time")
    assert len(llm.seen) == 1 and llm.seen[0][-1]["content"].startswith("make one more time")


def test_the_toggle_persists_in_the_settings_file(cfg, tmp_path, monkeypatch):
    monkeypatch.delenv("JEVH_NO_LOCAL_CONFIG", raising=False)   # (a test that ignores the saved file: this one reads it)
    cfg.workspace = tmp_path / "ws"
    assert user_settings.save_enhance(cfg, "on") is True
    assert (tmp_path / "ws" / "settings.yaml").read_text(encoding="utf-8").count("enabled: true") == 1
    assert enhance.settings(cfg.raw)["enabled"] is True
    fresh = load_config(cfg.source, settings_dir=cfg.workspace)
    assert enhance.settings(fresh.raw)["enabled"] is True   # (the next session reads it too)
    assert user_settings.save_enhance(cfg, "off") is False and enhance.settings(cfg.raw)["enabled"] is False


def test_the_page_has_the_chip_and_the_fold():
    page = (Path(__file__).resolve().parent.parent / "jevh" / "web" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="enhance"' in page and 'class="cchip tog"' in page
    assert '/api/config/enhance' in page and 'case "enhanced"' in page and 'enhHtml' in page
    assert "Enhanced prompt" in page


from pathlib import Path

from jevh.config import load_config


def test_the_next_turn_never_gets_the_last_turns_rewrite(cfg):
    """A rewrite belongs to its own turn: a `*` message right after one is the user's words, not the old rewrite."""
    llm = ScriptedLLM([ask_json("rewrite", "Make a one-page notes app saved to notes_app.html", "the app"), "Done.",
                       "Done again."])
    h = harness(cfg, llm)
    h.turn("make one more time")
    h.turn("* now write me a haiku about rain")
    assert "notes_app.html" not in _last_request(llm) and "haiku about rain" in _last_request(llm)


def test_a_paraphrase_of_a_clear_message_is_a_pass():
    """Live: a clear request came back reworded with nothing added - that is a pass, not an "Enhanced prompt"."""
    msg = "summarise the 3 PDFs in C:/reports into one page"
    assert not enhance.usable(msg, "Summarise the 3 PDFs located in C:/reports into a single one-page document.")[0]
    assert enhance.usable("add search", "Add a search box to notes_app.html that filters the notes by their text")[0]


def test_a_rewrite_that_fills_in_that_is_not_thrown_away():
    """Live (Strata, 3/3): "do that again but with 31 instead of 17" -> "What is 31 times 23?" was rejected twice over:
    17 "dropped" (the user swapped it out) and a "paraphrase" (two new words, but 23 came from the conversation)."""
    assert enhance.usable("do that again but with 31 instead of 17", "What is 31 times 23?") == (True, "")
    assert enhance.usable("use 5 rather than 3 columns", "Make the table in report.md 5 columns wide")[0]
    # a number kept out without being swapped is still a dropped number, and a reword is still a pass
    assert not enhance.usable("do 31 and 17", "What is 31 times 23?")[0]
    assert not enhance.usable("summarise the 3 PDFs in C:/reports into one page",
                              "Summarise the 3 PDFs located in C:/reports into a single one-page document.")[0]


def test_quick_toggles_from_many_threads_end_on_one_saved_state(cfg, tmp_path, monkeypatch):
    """Live: six quick taps sent six saves at once; one hit WinError 5 and the chip ended on the wrong state."""
    import threading
    monkeypatch.delenv("JEVH_NO_LOCAL_CONFIG", raising=False)
    cfg.workspace = tmp_path / "ws"
    user_settings.save_thinking(cfg, "low")   # (another saved choice: no save may lose it)
    errors: list[BaseException] = []

    def tap(on: bool) -> None:
        try:
            for _ in range(10):
                user_settings.save_enhance(cfg, on)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=tap, args=(i % 2 == 0,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    user_settings.save_enhance(cfg, False)
    fresh = load_config(cfg.source, settings_dir=cfg.workspace)
    assert enhance.settings(fresh.raw)["enabled"] is False and user_settings.enhance_enabled(cfg) is False
    assert "level: low" in (tmp_path / "ws" / "settings.yaml").read_text(encoding="utf-8")


def test_the_chip_sends_one_save_at_a_time():
    page = (Path(__file__).parent.parent / "jevh" / "web" / "static" / "index.html").read_text(encoding="utf-8")
    assert "if (ENH.saving) return;" in page and "if (!ENH.saving) $(\"enhance\").checked" in page
