"""The live board of a Blueprint team (jevh/team_board.py): what one assistant settles reaches the others at work before
their next step, two of them writing one file are told (the second is stopped once, before it writes), nobody finishes
over a note they have not read, a leader's team never shares a harness with the others, and the page shows the board."""
import re
import threading
import time

import pytest

from jevh import blueprint
from jevh.blueprint import Blueprints, run_blueprint
from jevh.jev import Jev
from jevh.llm import LLMResult
from jevh.orchestrator import Harness
from jevh.team_board import NOTE_CHARS, NOTES_EACH, Board, writes

from conftest import FakeSystemOne, py


# ---------------------------------------------------------------- which files does this code write?

@pytest.mark.parametrize("code,want", [
    ("open('a.txt', 'w').write('x')", [("a.txt", False)]),
    ("from pathlib import Path\nd = Path(r'C:\\t\\team')\n(d / 'css' / 'a.css').write_text('x')", [("C:/t/team/css/a.css", False)]),
    ("p = f'{team}/index.html'\nwith open(p, 'w') as f: f.write('x')", [("\0/index.html", True)]),
    ("import os\nopen(os.path.join(team, 'a.js'), mode='wb')", [("a.js", True)]),
    ("import shutil\nshutil.copy('mine.html', team + '/index.html')", [("/index.html".strip("/"), True)]),
    ("img.save(str(team / 'logo.png'))", [("logo.png", True)]),
    ("print(open('a.txt').read())\nopen('b.txt', 'r')\nopen('log.txt', 'a').write('x')", []),   # reads, and adding to the end
    ("for n in names: open(team / n, 'w')", []),                                                 # not readable from the code
    ("this is not python", []),
])
def test_the_files_code_writes_are_read_from_it(code, want):
    assert writes(code) == want


# ---------------------------------------------------------------- the board itself

@pytest.fixture
def team(tmp_path):
    d = tmp_path / "team"
    d.mkdir()
    b = Board(d)
    b.expect([("a", "Art", "draw it"), ("c", "Code", "build it")])
    return d, b, b.sit("a", "Art"), b.sit("c", "Code")


def test_a_note_reaches_the_others_once_and_whoever_starts_later(team):
    _, b, art, code = team
    assert "Code: build it" in art.brief() and "Art" not in art.brief().split("You share")[0]
    said = art.post("sprites are 32x32 PNG")
    assert "note #1" in said and "Code will read it" in said
    got = code.inbox()
    assert "#1 Art: sprites are 32x32 PNG" in got and "not from the user" in got
    assert code.inbox() == "" and art.inbox() == ""            # once, and never one's own
    late = b.sit("s", "Sound")
    assert "#1 Art: sprites are 32x32 PNG" in late.brief() and late.inbox() == ""


def test_the_board_has_limits(team):
    _, b, art, code = team
    assert "needs a text" in art.post("  ")
    assert f"cut to {NOTE_CHARS}" in art.post("x" * 5000) and len(b.notes[0]["text"]) == NOTE_CHARS
    art.post("same")
    assert "already" in art.post("same") and len(b.notes) == 2
    for i in range(NOTES_EACH):
        last = art.post(f"note {i}")
    assert "not posted" in last and len(b.notes) == NOTES_EACH


def test_alone_with_an_empty_board_nothing_is_said(tmp_path):
    assert Board(tmp_path).sit("a", "Art").brief() == ""


def test_writing_over_a_colleagues_file_is_stopped_once(team):
    d, b, art, code = team
    mine = f"open(r'{d / 'index.html'}', 'w').write('art')"
    assert art.before(mine) == ""
    (d / "index.html").write_text("art")
    assert art.after(mine) == ""                                # (it is Art's now)
    theirs = f"p = r'{d}'\nopen(p + '/index.html', 'w').write('code')"
    why = code.before(theirs)
    assert why.startswith("Not run: Art is working on index.html")
    assert [n["kind"] for n in b.notes] == ["clash"]            # (on the page)
    assert code.before(theirs) == ""                            # sent again: it runs...
    (d / "index.html").write_text("code!")
    assert "Art is working on index.html too" in code.after(theirs)
    assert "Code: I changed index.html" in art.inbox()          # ...and Art hears of it
    assert art.before(mine) == ""                               # (its own file: never stopped)


@pytest.mark.parametrize("code_", [
    "open('index.html', 'w').write('x')",                       # a file of that name in its own folder
    "print(open(team + '/index.html').read())",                 # reading it
    "open(team + '/other.html', 'w')",                          # another file
    "open(team + '/old/index.html.bak', 'w')",
])
def test_what_does_not_touch_a_colleagues_file_runs(team, code_):
    _, _, art, code = team
    art.post("mine", files=["index.html"])
    assert code.before(code_) == ""


def test_a_file_is_free_once_its_maker_is_done_and_a_claim_says_whose_it_is(team):
    d, b, art, code = team
    art.post("I do the page", files=str(d / "index.html"))
    assert "index.html is Art's" in code.post("me too", files=["index.html"])
    b.leave(art)
    assert code.before(f"open(r'{d}/index.html', 'w')") == ""


def test_two_at_once_are_only_blamed_for_files_their_code_names(team):
    d, b, art, code = team
    art.before("run('build')"), code.before("make('b.txt')")
    (d / "b.txt").write_text("x")
    art.after("run('build')"), code.after("make('b.txt')")
    assert b.owner == {"b.txt": code}
    (d / "TEAM.md").write_text("notes")                         # (everybody's)
    assert "TEAM.md" not in b.scan()


def test_an_unread_note_holds_final_once(team):
    _, _, art, code = team
    assert not code.hold_final()
    art.post("scores are ints")
    assert code.hold_final()
    code.inbox()
    art.post("another")
    assert not code.hold_final()


# ---------------------------------------------------------------- real harnesses, scripted models

class Cast:
    """One model for the whole team: it answers by which assistant is asking and how often it has asked. `script`:
    {title: [reply, or f(messages) -> reply]}."""
    name = "cast"

    def __init__(self, script):
        self.script, self.n, self.seen, self.lock = script, {}, {}, threading.Lock()

    def chat(self, messages):
        text = "\n".join(str(m["content"]) for m in messages if m["role"] == "user")
        who = re.search(r"Your part in the workflow \(([^)]+)\)", text)[1]
        with self.lock:
            i = self.n[who] = self.n.get(who, -1) + 1
            self.seen.setdefault(who, []).append([dict(m) for m in messages])
        r = self.script[who][i]
        return LLMResult(text=r(messages) if callable(r) else r, input_tokens=1, output_tokens=1, model="cast")


def _team(cfg, script, options=None, nodes=None, edges=(), on_activity=None):
    bps = Blueprints(cfg.workspace / "blueprint.db")
    nodes = nodes or [{"id": t.lower(), "kind": "agent", "title": t, "desc": f"part of {t}", "persona": "daily_assistant"}
                      for t in script]
    bp = bps.save("Team", nodes, list(edges), options={"parallel": 2, "check": False, **(options or {})})
    cast = Cast(script)
    out = run_blueprint(bp, "make it", bps.get, lambda oe: Harness(cfg, jev=Jev(cfg, FakeSystemOne()), llm_factory=lambda p: cast,
                                                                   on_event=oe), threading.Event(), 90, on_activity=on_activity)
    bps.close()
    return out, cast


def _last(messages):
    return str(messages[-1]["content"])


def test_what_one_settles_reaches_the_other_before_its_next_step(cfg):
    posted, lines = threading.Event(), []

    def art_done(messages):
        assert "note #1 is on the team board" in _last(messages)
        posted.set()
        return py("final('drawn')")

    def code_waits(messages):
        task = next(m["content"] for m in messages if "Your part in the workflow" in str(m["content"]))
        assert "Art: part of Art" in task and "team_say" in task      # (the note may be in already, after the task)
        posted.wait(20)
        return py("x = 1")

    def code_hears(messages):
        assert sum("#1 Art: sprites are 32x32" in str(m["content"]) for m in messages) == 1
        return py("final('built for 32x32')")
    out, cast = _team(cfg, {"Art": [py("print(team_say('sprites are 32x32'))"), art_done], "Code": [code_waits, code_hears]},
                      on_activity=lines.append)
    assert out["status"] == "ok", out
    assert [(n["title"], n["text"]) for n in out["board"]] == [("Art", "sprites are 32x32")]
    assert [a["text"] for a in lines if a["kind"] == "board"] == ["sprites are 32x32"]


def test_nobody_finishes_over_a_note_they_have_not_read(cfg):
    ready, posted = threading.Event(), threading.Event()

    def art(messages):
        ready.wait(20)
        return py("team_say('scores are whole numbers')\nfinal('ok')")

    def code(messages):
        ready.set()
        # (its code ends after Art's note is up: the note cannot have been in what it was given)
        return py("import time\ntime.sleep(3)\nfinal('built')")

    def code_again(messages):
        assert "final() was not accepted yet" in messages[-2]["content"] and "scores are whole numbers" in _last(messages)
        return py("final('built, whole numbers')")
    out, cast = _team(cfg, {"Art": [art], "Code": [code, code_again]})
    assert out["status"] == "ok" and {s["title"]: s["answer"] for s in out["nodes"]}["Code"] == "built, whole numbers"
    posted.set()


def test_the_second_to_write_a_file_is_stopped_before_it_does(cfg):
    made, stopped = threading.Event(), threading.Event()
    folder = "import re, pathlib\nt = pathlib.Path(re.search(r'shares one folder: (.+)', ctx['request'])[1].strip())\n"

    def art_waits(messages):
        made.set()
        stopped.wait(20)
        return py("final('mine')")

    def code_writes(messages):
        made.wait(20)
        return py(folder + "(t / 'index.html').write_text('code')")

    def code_told(messages):
        stopped.set()
        assert "Not run: Art is working on index.html" in _last(messages)
        return py(folder + "(t / 'game.js').write_text('code')\nfinal('in game.js')")
    out, _ = _team(cfg, {"Art": [py(folder + "(t / 'index.html').write_text('art')"), art_waits], "Code": [code_writes, code_told]})
    assert out["status"] == "ok", out
    home = cfg.workspace / "sessions" / out["session"] / "team"
    assert (home / "index.html").read_text() == "art" and (home / "game.js").read_text() == "code"
    assert [n["kind"] for n in out["board"]] == ["clash"]


@pytest.mark.parametrize("options", [{"board": False}, {"parallel": 1}])
def test_without_the_board_nothing_changes(cfg, options):
    out, cast = _team(cfg, {"Art": [py("print(team_say('hello'))"), py("final('a')")], "Code": [py("final('c')")]}, options)
    assert out["status"] == "ok" and "board" not in out
    assert "nothing was posted" in _last(cast.seen["Art"][1])
    assert "live board" not in str(cast.seen)


def test_the_board_is_kept_with_the_run_and_in_the_options(tmp_path):
    bps = Blueprints(tmp_path / "b.db")
    b = bps.save("T", [{"id": "a", "title": "A"}], [], options={"board": False})
    assert b["options"] == {"board": False} and blueprint.options(b, bps.cfg)["board"] is False
    assert blueprint.options({}, bps.cfg)["board"] is True
    rid = bps._run("INSERT INTO runs(bp_id, request, status) VALUES (?,?,?)", (b["id"], "go", "running")).lastrowid
    bps.finish_run(rid, "ok", board=[{"n": 1, "title": "A", "text": "hi"}])
    assert bps.runs(b["id"])[0]["board"][0]["text"] == "hi"
    bps.close()


# ---------------------------------------------------------------- a leader beside others

def test_a_leader_and_its_team_never_share_a_harness_with_those_beside_them(tmp_path):
    """A leader's team used to start on the run's own harness, whoever was at work on it."""
    lock, at, peak, clash = threading.Lock(), [0], [0], []

    class H:
        session = "s"

        def __init__(self):
            self.busy = False

        def turn(self, p, force=None, model=None):
            with lock:
                if self.busy:
                    clash.append(p[-80:])
                self.busy, at[0] = True, at[0] + 1
                peak[0] = max(peak[0], at[0])
            lead = "You are the lead" in p
            time.sleep(0.02 if lead else 0.25)
            with lock:
                self.busy, at[0] = False, at[0] - 1
            a = "done"
            if lead:
                a = ('```json\n{"assign": [{"worker": "M1", "brief": "x"}, {"worker": "M2", "brief": "y"}, {"worker": "M3", "brief": "z"}]}\n```'
                     if "round 1 of" in p else '```json\n{"done": true, "answer": "led"}\n```')
            return type("R", (), {"answer": a, "tasks": [], "cancelled": False})()

        def cancel(self): pass
        def close(self): pass
    bps = Blueprints(tmp_path / "b.db")
    n = lambda i, **k: {"id": i, "kind": "agent", "title": i.upper(), "desc": "d", **k}  # noqa: E731
    b = bps.save("T", [n("x"), n("lead", lead=True), n("y"), n("m1"), n("m2"), n("m3")],
                 [{"from": m, "to": "lead"} for m in ("m1", "m2", "m3")], options={"parallel": 4, "check": False})
    out = run_blueprint(b, "go", bps.get, lambda oe: H(), threading.Event(), 60)
    assert out["status"] == "ok" and "[LEAD]\nled" in out["answer"]
    assert not clash and 3 <= peak[0] <= 4
    bps.close()
