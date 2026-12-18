"""Standing answers (jevh/standing.py): a file in the user's home folder that unattended runs read."""
import threading

from jevh import blueprint, calendar, standing
from jevh.blueprint import Blueprints, run_blueprint


def home(tmp_path, monkeypatch, text=None):
    monkeypatch.setenv("JEVH_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    if text is not None:
        (tmp_path / "home" / standing.FILE).write_text(text, encoding="utf-8")


def test_without_a_file_nothing_changes(tmp_path, monkeypatch):
    home(tmp_path, monkeypatch)
    assert standing.text() == "" and standing.block() == ""


def test_a_test_run_ignores_the_real_home_folder(monkeypatch):
    monkeypatch.delenv("JEVH_HOME", raising=False)      # (the suite sets JEVH_NO_LOCAL_CONFIG: the real ~/.jevh is not read)
    assert standing.path() is None


def test_the_file_is_read_capped_and_labelled(tmp_path, monkeypatch):
    home(tmp_path, monkeypatch, "- Tone: short.\n")
    assert "Tone: short." in standing.block() and "standing answers" in standing.block()
    home(tmp_path, monkeypatch, "x" * (standing.CAP + 50))
    assert "cut here" in standing.text() and len(standing.text()) < standing.CAP + 100


def test_the_example_file_ships_and_is_readable(tmp_path, monkeypatch):
    from jevh.config import ROOT
    ex = (ROOT / "docs" / "examples" / "standing-answers.example.md").read_text(encoding="utf-8")
    home(tmp_path, monkeypatch, ex)
    assert "Timezone" in standing.text()


class Said:
    session = "s"

    def __init__(self, on_event=None):
        self.prompts, self.on_event = [], on_event

    def turn(self, prompt, force=None):
        self.prompts.append(prompt)
        if self.on_event:   # the worker asks, and gets the harness's stand-in answer
            self.on_event("question", {"question": {"id": "q1", "options": [], "question": "Which tone?"}})
        return type("R", (), {"answer": "done", "tasks": [], "cancelled": False})()

    def answer(self, qid, text):
        self.given = text

    def cancel(self):
        pass

    def close(self):
        pass


def test_a_calendar_task_gets_the_answers_in_its_request_and_as_the_answer_to_a_question(tmp_path, monkeypatch):
    home(tmp_path, monkeypatch, "- Tone: short and plain.\n")
    made = []

    def make(on_event):
        made.append(Said(on_event))
        return made[0]
    out = calendar.run_event({"id": 1, "name": "x", "prompt": "write the note", "persona": None}, make, threading.Event(), 30)
    assert out["status"] == "ok"
    assert made[0].prompts[0].startswith("write the note") and "Tone: short and plain." in made[0].prompts[0]
    assert "Tone: short and plain." in made[0].given and "best judgement" in made[0].given


def test_a_blueprint_worker_is_given_them_too_and_without_a_file_the_prompt_is_unchanged(tmp_path, monkeypatch):
    node = {"title": "W", "kind": "agent", "desc": "do it"}
    home(tmp_path, monkeypatch)
    plain = blueprint._node_prompt("r", node, [], 8000)
    home(tmp_path, monkeypatch, "- Sam is a friend.\n")
    withit = blueprint._node_prompt("r", node, [], 8000)
    assert "Sam is a friend." in withit and withit.startswith(plain)
