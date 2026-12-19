"""Standing answers: what the user would say if asked, for runs where nobody is there to ask.

A Calendar task or a Blueprint run answers every question with "use your best judgement", so the worker guesses the
user's taste each time (which folder, what tone, morning or evening, which account). A file the user writes once,
`standing-answers.md` in their home folder (`~/.jevh`, or JEVH_HOME; see docs/your-data.md), is read by those runs and
given to the worker: in its request, and as the answer to any question it still asks. It is the user's own file, never
tracked: docs/examples/standing-answers.example.md shows the shape. No file, no change.
"""
from __future__ import annotations

import os
from pathlib import Path

FILE = "standing-answers.md"
CAP = 4000      # characters read: it goes into every unattended worker's prompt


def path() -> Path | None:
    """The file, when there is one. A test run (JEVH_NO_LOCAL_CONFIG) ignores the real home folder unless JEVH_HOME names one."""
    from .config import home_path
    if not os.environ.get("JEVH_HOME") and os.environ.get("JEVH_NO_LOCAL_CONFIG"):
        return None
    p = home_path() / FILE
    return p if p.is_file() else None


def text() -> str:
    """The user's standing answers (at most CAP characters), or ''."""
    p = path()
    if p is None:
        return ""
    try:
        s = p.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return s[:CAP] + ("\n[... cut here: the file is longer than the harness reads]" if len(s) > CAP else "")


def block() -> str:
    """What to add to an unattended worker's request: '' without a file."""
    s = text()
    return ("\n\n(The user's standing answers, written for runs where nobody is there to ask. Use them instead of guessing "
            "whenever they cover a choice you would otherwise make up:\n" + s + "\n)") if s else ""
