"""`paragon -c` run where nobody sits at the terminal (a script, stdin closed or not a tty): a question the assistant
asks gets the "(no answer)" default instead of an EOFError traceback that kills the turn. Offline."""
from rich.console import Console

from jevh import cli


def test_nobody_is_at_the_terminal(monkeypatch):
    def no_terminal(prompt=""): raise EOFError   # (what input() does when stdin is closed: `paragon -c ... < /dev/null`)
    monkeypatch.setattr("builtins.input", no_terminal)
    assert cli.read_answer({"question": "Which folder?"}, Console()) == "(no answer)"


def test_a_secret_question_gets_the_same_answer(monkeypatch):
    def hidden(prompt=""): raise EOFError   # (getpass wants a terminal even harder than input does)
    monkeypatch.setattr(cli.getpass, "getpass", hidden)
    assert cli.read_answer({"question": "the token?", "secret": True}, Console()) == "(no answer)"


def test_a_typed_answer_is_used_and_a_blank_line_falls_back(monkeypatch):
    answers = iter(["the invoices folder", "   ", ""])   # (input() hands back the line without its newline)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.read_answer({"question": "which one?"}, Console()) == "the invoices folder"
    assert cli.read_answer({"question": "which one?"}, Console()) == "(no answer)"   # (blank line)
    assert cli.read_answer({"question": "which one?"}, Console()) == "(no answer)"   # (nothing typed)
