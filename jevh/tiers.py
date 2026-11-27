"""Tiers: what Jev reads on a turn stays small however many skills and personas there are.

Every skill has a home: the persona(s) Jev says would use it (Forge.assign_skill). A persona's first tier is its own
skills that are in use; everything else it may be offered is its second tier. A skill or persona nobody has used for a
while moves back a tier by itself, and moves forward again the moment it is used. Nothing is deleted, and the two tiers
together are exactly what `Persona.offered_skill` allows, so this changes what Jev reads, never what a persona may be shown.

Jev reads one Choice's worth (`seats`). The first tier sits down first; the second tier can be huge, so it is cut down without
asking Jev: a request is compared by its words with what each entry says it is for (`shortlist`), and the entries it shares a
word with compete in that same Choice. They do not wait until the first tier has failed: live, a wrong first-tier skill
nearly always looks good enough, and the skill that had moved back was found 15% of the time that way (evals/skill_tier_cases.py).

Before the first assignment (`/assign`) nothing is tiered: `skill_shelves` returns None and picking works as it did.
State lives in <workspace>/tiers.db. Design and numbers: docs/architecture/24-tiers.md, evals/skill_tier_cases.py.
"""
from __future__ import annotations

import math
import re
import sqlite3
import time
from pathlib import Path
from typing import Iterable

DAY = 86400.0
DEFAULTS = {"enabled": True, "skill_idle_days": 30, "skill_keep": 5, "persona_idle_days": 60, "persona_keep": 8,
            "share": 0.30}
STOP = frozenset("""a about after again all also an and any are as ask asked at be been but by can could did do does doing done
for from get give go going got had has have help how i if in into is it its just know let like make me more my need needs
no not now of on one only or other our out over please should show so some still tell than that the their them then there
these they this to too up us use used using want was we were what when where which who why will with would you your
guide skill task user assistant""".split())
_WORD = re.compile(r"[a-z0-9]+")


def _stem(word: str) -> str:
    """Near enough to match "emails" with "email" and "scheduling" with "schedule"; never shown to anyone."""
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[:-len(suffix)]
    return word


def words(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in STOP}


def shortlist(request: str, options: dict[str, str], n: int) -> list[str]:
    """The options the request shares words with, best first and at most `n`: rare shared words count for more."""
    want = words(request)
    docs = {name: words(f"{name.replace('-', ' ').replace('_', ' ')} {text}") for name, text in options.items()}
    df: dict[str, int] = {}
    for doc in docs.values():
        for w in doc & want:
            df[w] = df.get(w, 0) + 1
    scored = {name: sum(math.log(1 + len(docs) / df[w]) for w in doc & want) for name, doc in docs.items()}
    return sorted((name for name, s in scored.items() if s > 0), key=lambda name: -scored[name])[:n]


def seats(request: str, first: dict[str, str], second: dict[str, str], n: int, reserve: int = 5) -> list[str]:
    """Who Jev reads, at most `n`. First-tier entries in their order (the ones sharing a word with the request ahead of the
    rest), and second-tier entries sharing a word take what is left, with `reserve` seats kept for them."""
    near_first = shortlist(request, first, n)
    near_second = shortlist(request, second, n)
    room = max(n - min(reserve, len(near_second)), 1)
    own = list(dict.fromkeys(near_first + list(first)))[:room]
    return own + near_second[:n - len(own)]


def fresh(names: Iterable[str], last: dict[str, float], idle_days: float, keep: int, now: float) -> set[str]:
    """The names in the first tier: used within `idle_days`, and always the `keep` most recently used. A name with no
    record counts as just seen, so nothing moves back before it has had its time."""
    order = sorted(names, key=lambda n: -last.get(n, now))
    return {n for i, n in enumerate(order) if i < keep or now - last.get(n, now) < idle_days * DAY}


class Tiers:
    def __init__(self, path: Path, settings: dict | None = None):
        self.path = Path(path)
        self.settings = {**DEFAULTS, **(settings or {})}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS homes (skill TEXT, persona TEXT, by TEXT, ts REAL, PRIMARY KEY (skill, persona))")
            db.execute("CREATE TABLE IF NOT EXISTS looked (skill TEXT PRIMARY KEY, ts REAL)")   # asked, home or not
            db.execute("CREATE TABLE IF NOT EXISTS used (kind TEXT, name TEXT, last_used REAL, uses INTEGER DEFAULT 0, "
                       "PRIMARY KEY (kind, name))")

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    @property
    def enabled(self) -> bool:
        return bool(self.settings["enabled"])

    # -- homes ---------------------------------------------------------------------------
    def started(self) -> bool:
        """Whether anything has been assigned yet: until then nothing is tiered."""
        with self._db() as db:
            return db.execute("SELECT 1 FROM looked LIMIT 1").fetchone() is not None

    def homes(self) -> dict[str, list[str]]:
        """Skill -> the personas it lives with, for every skill Jev has looked at ([] = none of them fits it)."""
        with self._db() as db:
            out: dict[str, list[str]] = {r[0]: [] for r in db.execute("SELECT skill FROM looked")}
            for skill, persona in db.execute("SELECT skill, persona FROM homes ORDER BY ts"):
                out.setdefault(skill, []).append(persona)
        return out

    def set_home(self, skill: str, personas: Iterable[str], by: str = "jev", now: float | None = None) -> None:
        """Replace where a skill lives. Its clock starts now if it has none, so a new skill is not moved back at once."""
        now = time.time() if now is None else now
        with self._db() as db:
            db.execute("DELETE FROM homes WHERE skill=?", (skill,))
            db.executemany("INSERT OR REPLACE INTO homes VALUES (?,?,?,?)", [(skill, p, by, now) for p in personas])
            db.execute("INSERT OR REPLACE INTO looked VALUES (?,?)", (skill, now))
            db.execute("INSERT OR IGNORE INTO used (kind, name, last_used) VALUES ('skill',?,?)", (skill, now))

    def add_home(self, skill: str, persona: str, by: str = "used") -> None:
        """A persona that needed a skill from its second tier gets it in its first from now on."""
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO homes VALUES (?,?,?,?)", (skill, persona, by, time.time()))
            db.execute("INSERT OR IGNORE INTO looked VALUES (?,?)", (skill, time.time()))

    def drop_persona(self, persona: str) -> list[str]:
        """A persona is gone: its skills are looked at again by the next /assign. -> the skills left without a home."""
        with self._db() as db:
            skills = [r[0] for r in db.execute("SELECT skill FROM homes WHERE persona=?", (persona,))]
            db.execute("DELETE FROM homes WHERE persona=?", (persona,))
            left = [s for s in skills if not db.execute("SELECT 1 FROM homes WHERE skill=?", (s,)).fetchone()]
            db.executemany("DELETE FROM looked WHERE skill=?", [(s,) for s in left])
        return left

    # -- use -----------------------------------------------------------------------------
    def touch(self, kind: str, name: str, at: float | None = None) -> None:
        """`kind` ("skill" | "persona") was used: it goes to the first tier if it was not there."""
        at = time.time() if at is None else at
        with self._db() as db:
            db.execute("INSERT INTO used (kind, name, last_used, uses) VALUES (?,?,?,1) ON CONFLICT (kind, name) "
                       "DO UPDATE SET last_used=max(last_used, excluded.last_used), uses=uses+1", (kind, name, at))

    def seed(self, kind: str, last: dict[str, float]) -> None:
        """Dates from before tiers existed (when each persona last had a turn). Newer records win."""
        with self._db() as db:
            db.executemany("INSERT INTO used (kind, name, last_used) VALUES (?,?,?) ON CONFLICT (kind, name) "
                           "DO UPDATE SET last_used=excluded.last_used WHERE uses=0",
                           [(kind, n, t) for n, t in last.items()])

    def last_used(self, kind: str) -> dict[str, float]:
        with self._db() as db:
            return dict(db.execute("SELECT name, last_used FROM used WHERE kind=?", (kind,)).fetchall())

    def carry_over(self, kind: str, from_names: Iterable[str], into: str) -> dict:
        """A merge: the skill that replaces several keeps what they earned - their uses added up, the newest date,
        every home they had - so consolidating never demotes a skill the worker actually uses (jevh/consolidate.py).
        The originals' rows are left alone: an unmerge puts them back in the roster with their history intact."""
        names = list(from_names)
        if not names:
            return {}
        marks = ",".join("?" * len(names))
        now = time.time()
        with self._db() as db:
            rows = db.execute(f"SELECT last_used, uses FROM used WHERE kind=? AND name IN ({marks})",
                              [kind, *names]).fetchall()
            uses = sum(r[1] or 0 for r in rows)
            last = max([r[0] for r in rows] or [now])
            db.execute("INSERT INTO used (kind, name, last_used, uses) VALUES (?,?,?,?) ON CONFLICT (kind, name) "
                       "DO UPDATE SET last_used=max(last_used, excluded.last_used), "
                       "uses=uses+COALESCE(excluded.uses, 0)", (kind, into, last, uses))
            homes = [r[0] for r in db.execute(f"SELECT persona FROM homes WHERE skill IN ({marks})", names)]
            for persona in dict.fromkeys(homes):
                db.execute("INSERT OR REPLACE INTO homes VALUES (?,?,?,?)", (into, persona, "merged", now))
            db.execute("INSERT OR REPLACE INTO looked VALUES (?,?)", (into, now))
        return {"uses": uses, "last_used": last, "homes": list(dict.fromkeys(homes))}


    def _note(self, kind: str, names: Iterable[str], now: float) -> None:
        with self._db() as db:
            db.executemany("INSERT OR IGNORE INTO used (kind, name, last_used) VALUES (?,?,?)", [(kind, n, now) for n in names])

    # -- shelves -------------------------------------------------------------------------
    def skill_shelves(self, persona, roster: dict, now: float | None = None) -> tuple[list[str], list[str]] | None:
        """(first tier, second tier) of skill names for `persona`, or None when nothing is tiered yet. A skill Jev has
        not looked at yet stays in the first tier of every persona allowed it, so nothing falls away before /assign."""
        if not self.enabled or not self.started():
            return None
        now = time.time() if now is None else now
        s = self.settings
        homes, last = self.homes(), self.last_used("skill")
        offered = [n for n, skill in roster.items() if persona.offered_skill(skill)]
        own = [n for n in offered if persona.name in homes.get(n, []) or roster[n].owner == persona.name]
        keep = fresh(own, last, float(s["skill_idle_days"]), int(s["skill_keep"]), now)
        first = sorted((n for n in offered if n in keep or n not in homes), key=lambda n: -last.get(n, now))   # latest first
        chosen = set(first)
        return first, [n for n in offered if n not in chosen]

    def persona_docs(self, personas: dict, roster: dict) -> dict[str, str]:
        """What each persona is for, its skills included: "deload" is in no persona's description, but it is in its skill's."""
        out = {n: p.description for n, p in personas.items()}
        for skill, homes in self.homes().items():
            for n in homes:
                if n in out and skill in roster:
                    out[n] += f" {roster[skill].description}"
        return out

    def persona_shelves(self, personas: dict, pinned: Iterable[str] = (), now: float | None = None) -> tuple[dict, dict]:
        """(first tier, second tier) of personas. `pinned` (the default persona, the one the conversation is with) stay
        in the first whatever their dates."""
        if not self.enabled:
            return personas, {}
        now = time.time() if now is None else now
        s = self.settings
        self._note("persona", personas, now)
        pinned = {p for p in pinned if p in personas}
        rest = [n for n in personas if n not in pinned]
        keep = fresh(rest, self.last_used("persona"), float(s["persona_idle_days"]),
                     max(0, int(s["persona_keep"]) - len(pinned)), now) | pinned
        return ({n: p for n, p in personas.items() if n in keep}, {n: p for n, p in personas.items() if n not in keep})
