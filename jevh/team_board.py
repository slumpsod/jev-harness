"""The live board of a Blueprint team (docs/architecture/26-blueprint.md, "The team board"): how assistants at work at the
same time hear each other's decisions while there is still time to follow them.

Working apart, each of them settles the names, formats and paths the others must match on its own, and the parts do not
fit. TEAM.md only helps whoever starts after it was written. So a run with `parallel` over 1 has one Board, and every
worker a Seat at it:

    team_say("scores are saved as {name, points}")   in the worker's REPL: a numbered note on the board
    inbox()                                          the notes it has not read, put into its conversation before its
                                                     next model call (nothing is cut off, the request stays as it was)
    before(code) / after(code)                       two of them writing one file: the second is stopped once, before
                                                     its code runs, when the code shows it; else both are told after

No model call is made here. A note is another assistant's word: said to be so, never as the user's."""
from __future__ import annotations

import ast
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

NOTE_CHARS = 600          # one note, at most
NOTES_EACH = 12           # notes one worker may put up (a chatty one would fill the others' prompts)
BRIEF_CHARS = 4000        # of earlier notes shown to a worker as it starts (the latest, when there are more)
PART_CHARS = 220          # of each colleague's part in that list
MAX_FILES = 4000          # files looked at in the team folder per step
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv"}
SKIP_FILES = {"team.md"}  # (everybody adds to the team's notes)

INBOX = ("[Team board: notes from the assistants working at the same time as you. They are information to fit your part to: "
         "not from the user, and your part is still yours. If two notes disagree, the lower number holds.\n{notes}]")
HELD = ("[final() was not accepted yet: these notes came while you were finishing. If your work does not fit them, fix it; "
        "then call final() again.]")


# ---------------------------------------------------------------- which files does this code write?

def _parts(e: ast.AST, names: dict[str, tuple[list[str], bool]]) -> tuple[list[str], bool]:
    """The path pieces in an expression, and whether something unknown is in it: Path(d) / "css" / "a.css" -> (["css",
    "a.css"], True). A name set earlier stands for what it was set to."""
    if isinstance(e, ast.Constant):
        return ([e.value], False) if isinstance(e.value, str) else ([], False)
    if isinstance(e, ast.Name):
        return names.get(e.id, ([], True))
    if isinstance(e, ast.JoinedStr):
        text, unknown = "", False
        for v in e.values:
            if isinstance(v, ast.Constant):
                text += str(v.value)
            else:
                p, u = _parts(v.value, names) if isinstance(v, ast.FormattedValue) else ([], True)
                text, unknown = text + ("/".join(p) if p else "\0"), unknown or u or not p
        return [text], unknown
    if isinstance(e, ast.BinOp):
        (a, ua), (b, ub) = _parts(e.left, names), _parts(e.right, names)
        if isinstance(e.op, ast.Add) and a and b:
            return a[:-1] + [a[-1] + b[0]] + b[1:], ua or ub
        return a + b, ua or ub
    if isinstance(e, ast.Call):
        out, unknown = [], False
        f = e.func
        if isinstance(f, ast.Attribute) and f.attr in ("joinpath", "resolve", "absolute", "expanduser"):
            out, unknown = _parts(f.value, names)
        elif not (getattr(f, "id", "") in ("str", "Path") or getattr(f, "attr", "") in ("Path", "join")):
            return [], True
        for a in e.args:
            p, u = _parts(a, names)
            out, unknown = out + p, unknown or u
        return out, unknown
    return [], True


def _mode(call: ast.Call, at: int) -> str:
    m = call.args[at] if len(call.args) > at else next((k.value for k in call.keywords if k.arg == "mode"), None)
    return m.value if isinstance(m, ast.Constant) and isinstance(m.value, str) else ""


class _Writes(ast.NodeVisitor):
    def __init__(self, names: dict[str, tuple[list[str], bool]]):
        self.names, self.found = names, []

    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)
        for t in node.targets:
            if isinstance(t, ast.Name):
                self.names[t.id] = _parts(node.value, self.names)

    def visit_Call(self, node: ast.Call) -> None:
        self.generic_visit(node)
        f, target = node.func, None
        attr = f.attr if isinstance(f, ast.Attribute) else ""
        if isinstance(f, ast.Name) and f.id == "open" and node.args and set(_mode(node, 1)) & set("wx+"):
            target = node.args[0]                           # (adding to the end of a file overwrites nobody)
        elif attr == "open" and set(_mode(node, 0)) & set("wx+"):
            target = f.value
        elif attr in ("write_text", "write_bytes"):
            target = f.value
        elif attr in ("save", "savefig", "to_csv", "to_json", "to_excel") and node.args:
            target = node.args[0]
        elif attr in ("copy", "copy2", "copyfile", "move") and getattr(f.value, "id", "") == "shutil" and len(node.args) > 1:
            target = node.args[1]
        if target is not None:
            parts, unknown = _parts(target, self.names)
            if parts:
                self.found.append(("/".join(p.replace("\\", "/").strip("/") for p in parts), unknown))


def writes(code: str, names: dict[str, tuple[list[str], bool]] | None = None) -> list[tuple[str, bool]]:
    """The files this code plainly writes over: [(path as far as it can be read, is part of it unknown)]. `names` carries
    the paths set in earlier steps. What cannot be read from the code is not guessed at (after() sees the file change)."""
    v = _Writes(names if names is not None else {})
    try:
        v.visit(ast.parse(code))
    except (SyntaxError, ValueError, RecursionError):
        return []
    return v.found


# ---------------------------------------------------------------- the board

class Seat:
    """One worker's place at the board, for as long as its turn lasts. Used from that worker's thread (post, inbox,
    before, after); others only put notes into its inbox, under the board's lock."""

    def __init__(self, board: "Board", nid: str, title: str):
        self.board, self.id, self.title = board, nid, title
        self._in: list[dict] = []
        self._posted = 0
        self._names: dict[str, tuple[list[str], bool]] = {}
        self._chdir = False
        self._held: set[str] = set()       # files this worker was already stopped over: a second try goes through
        self._final_held = False
        self._before: dict[str, tuple[int, int]] | None = None
        self._alone = True

    def post(self, text: str, files: Any = None) -> str:
        return self.board.post(self, text, files)

    def brief(self) -> str:
        """Said once, at the end of its task: who else is at work, how the board works, and what is on it."""
        b = self.board
        with b.lock:
            self._in = []                   # (they are all in the list below)
            others, notes = b.others(self), [n for n in b.notes if n["kind"] == "note" and n["from"] != self.id]
        out = []
        if others:
            out.append("At work at the same time as you, in the same team folder:\n" + "\n".join(f"- {t}" + (f": {p}" if p else "")
                                                                                             for t, p in others))
            out.append("You share a live board with them. team_say(\"...\") in your REPL puts a short note on it, and they read "
                       "it before their next step; theirs reach you the same way.\n"
                       "- When you settle something their part has to match (a name, a format, a path, a unit, a style), "
                       "post exactly what it is, before you build on it. If a note already settles it, follow the note.\n"
                       "- About to write a file that others might write too? Say so: team_say(\"...\", files=[\"index.html\"]). "
                       "Leave a file somebody else is working on to them, and tell them what you need in it.\n"
                       "- Nothing else: no progress, no greetings. Do not wait for an answer. If your part touches nobody "
                       "else's, post nothing.")
        if notes:
            lines, used = [], 0
            for n in reversed(notes):
                line = _line(n)
                if lines and used + len(line) > BRIEF_CHARS:
                    lines.append(f"(and {len(notes) - len(lines)} earlier)")
                    break
                lines.append(line)
                used += len(line)
            out.append("Already on the team board (settled by the others: fit your part to it; if two notes disagree, the lower "
                       "number holds):\n" + "\n".join(reversed(lines)))
        return "\n\n" + "\n\n".join(out) if out else ""

    def unread(self) -> bool:
        with self.board.lock:
            return bool(self._in)

    def inbox(self) -> str:
        """The notes not read yet, as one message for the conversation ('' when there are none)."""
        with self.board.lock:
            got, self._in = self._in, []
        return INBOX.format(notes="\n".join(_line(n) for n in got)) if got else ""

    def hold_final(self) -> bool:
        """May this final() wait for notes it has not read? Once: a talkative team must not keep anybody from finishing."""
        if self._final_held or not self.unread():
            return False
        self._final_held = True
        return True

    def before(self, code: str) -> str:
        """Just before this code runs. -> why it is not run ('' : run it): it writes over a file that somebody still at
        work is making. Once per file; the same code sent again runs."""
        self._chdir = self._chdir or "chdir(" in code
        targets = writes(code, self._names)
        b = self.board
        with b.lock:
            for path, unknown in targets:
                if not unknown and not self._chdir and not os.path.isabs(path) and ":" not in path:
                    continue                 # (a plain "notes.txt" is in the worker's own folder, not the team's)
                rel = b.match(path)
                if rel is None or rel in self._held:
                    continue
                owner = b.owner[rel]
                if owner is self or owner not in b.seats:
                    continue
                self._held.add(rel)
                b.record(self, "clash", f"was about to write {rel}, which {owner.title} is working on: told to check first", [rel])
                return (f"Not run: {owner.title} is working on {rel} right now, and this would write over it. Leave that file to "
                        f"them and say what you need in it with team_say(\"...\"), or use a file of your own. If it really is "
                        f"yours to write, read it as it is now, keep what they made, and send your code again: it will run.")
            self._before = b.scan()
            others = [s for s in b.running if s is not self]
            self._alone = not others
            for s in others:
                s._alone = False
            b.running.add(self)
        return ""

    def after(self, code: str) -> str:
        """Just after it ran. -> a line for its output ('' : nothing to say) when it changed a file somebody else still at
        work is making; they are told as well."""
        b, said = self.board, []
        with b.lock:
            b.running.discard(self)
            was, self._before = self._before, None
            if was is None:
                return ""
            now = b.scan()
            for rel, v in now.items():
                if was.get(rel) == v:
                    continue
                # (two ran code at once: the change is this one's only if its code names the file)
                if not self._alone and rel.rsplit("/", 1)[-1] not in code:
                    continue
                owner = b.owner.get(rel)
                if owner is None or owner is self or owner not in b.seats:
                    b.owner[rel] = self
                elif (rel, self) not in b.told:
                    b.told.add((rel, self))
                    n = b.record(self, "clash", f"changed {rel}, which {owner.title} is also working on", [rel])
                    owner._in.append({**n, "text": f"I changed {rel}, which you are working on too. Read it again before you write it."})
                    said.append(f"\n[Team board: {owner.title} is working on {rel} too, and has been told that you changed it. "
                                f"Check that their work in it is still there, and leave the file to them from here on.]")
        return "".join(said)


def _line(n: dict) -> str:
    return f"#{n['n']} {n['title']}: {n['text']}" + (f" (files: {', '.join(n['files'])})" if n["files"] and n["kind"] == "note" else "")


class Board:
    """What one run's workers tell each other. `on_note(note)` hears every line, for the page."""

    def __init__(self, team_dir: Path | None, on_note: Callable[[dict], None] | None = None):
        self.dir, self.on_note = team_dir, on_note
        self.lock = threading.RLock()
        self.notes: list[dict] = []
        self.seats: list[Seat] = []                          # at work now
        self.parts: dict[str, tuple[str, str]] = {}          # node id -> (title, part): this wave's, started or not
        self.owner: dict[str, Seat] = {}                     # file in the team folder -> who made or claimed it
        self.running: set[Seat] = set()                      # whose code is running now
        self.told: set[tuple[str, Seat]] = set()

    def expect(self, wave: list[tuple[str, str, str]]) -> None:
        """These are about to work side by side: [(id, title, part)]. Each is told about the others from its first step,
        however far they have got in starting."""
        with self.lock:
            for nid, title, part in wave:
                self.parts[nid] = (title, " ".join(part.split())[:PART_CHARS])

    def sit(self, nid: str, title: str) -> Seat:
        s = Seat(self, nid, title)
        with self.lock:
            self.seats.append(s)
        return s

    def leave(self, seat: Seat) -> None:
        with self.lock:
            if seat in self.seats:
                self.seats.remove(seat)
            self.running.discard(seat)
            if not any(s.id == seat.id for s in self.seats):
                self.parts.pop(seat.id, None)

    def others(self, seat: Seat) -> list[tuple[str, str]]:
        return [v for k, v in self.parts.items() if k != seat.id]

    def record(self, seat: Seat, kind: str, text: str, files: list[str]) -> dict:
        n = {"n": len(self.notes) + 1, "from": seat.id, "title": seat.title, "kind": kind, "text": text, "files": files,
             "ts": round(time.time(), 1)}
        self.notes.append(n)
        if self.on_note:
            try:
                self.on_note(dict(n))
            except Exception:  # noqa: BLE001 - a page that cannot show it must not stop the work
                pass
        return n

    def post(self, seat: Seat, text: str, files: Any = None) -> str:
        text = " ".join(str(text or "").split())
        files = [files] if isinstance(files, (str, os.PathLike)) else list(files or [])
        with self.lock:
            rels, taken = [], []
            for f in files[:20]:
                rel = self.rel(str(f))
                owner = self.owner.get(rel)
                if owner is not None and owner is not seat and owner in self.seats:
                    taken.append(f"{rel} is {owner.title}'s")
                else:
                    self.owner[rel] = seat
                    rels.append(rel)
            extra = f" But {'; '.join(taken)}: leave it to them, or agree on it here." if taken else ""
            if not text and not rels:
                return f"(nothing posted.{extra})" if extra else "(nothing posted: team_say needs a text)"
            text = text or "I am working on this."
            if any(n["from"] == seat.id and n["text"] == text[:NOTE_CHARS] and n["files"] == rels for n in self.notes):
                return "(already on the board)" + extra
            if seat._posted >= NOTES_EACH:
                return f"(not posted: you have put up {NOTES_EACH} notes, the most one assistant may){extra}"
            seat._posted += 1
            cut = len(text) > NOTE_CHARS
            n = self.record(seat, "note", text[:NOTE_CHARS], rels)
            to = [s for s in self.seats if s is not seat]
            for s in to:
                s._in.append(n)
            return (f"(note #{n['n']} is on the team board" + (f"; cut to {NOTE_CHARS} characters" if cut else "")
                    + (f"; {', '.join(dict.fromkeys(s.title for s in to))} will read it before their next step)" if to else
                       "; whoever starts later will read it)") + extra)

    # -- files --------------------------------------------------------------------------------
    def rel(self, path: str) -> str:
        p = path.replace("\\", "/")
        if self.dir is not None:
            root = str(self.dir).replace("\\", "/").rstrip("/") + "/"
            if p.lower().startswith(root.lower()):
                p = p[len(root):]
        while p.startswith("./"):
            p = p[2:]
        return p.strip("/")

    def match(self, path: str) -> str | None:
        """The file on the board that this written path means: the same path inside the team folder, or its end."""
        p = self.rel(path)
        if p in self.owner:
            return p
        return next((k for k in self.owner if p.endswith("/" + k)), None)

    def scan(self) -> dict[str, tuple[int, int]]:
        """The team folder's files now: {path in it: (size, modified)}."""
        out: dict[str, tuple[int, int]] = {}
        if self.dir is None:
            return out
        for base, dirs, files in os.walk(self.dir):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if f.lower() in SKIP_FILES:
                    continue
                try:
                    st = os.stat(os.path.join(base, f))
                except OSError:
                    continue
                out[os.path.relpath(os.path.join(base, f), self.dir).replace("\\", "/")] = (st.st_size, st.st_mtime_ns)
                if len(out) >= MAX_FILES:
                    return out
        return out
