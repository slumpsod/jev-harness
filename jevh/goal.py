"""/goal: a long task worked the S.W.T.E.I.M. way - Start With The End In Mind. Benched live in
evals/bench/goal_swteim.py (results below; goal_swteim_summary.txt).

    /goal <request>     the request runs as a normal turn, with two changes for its lead worker:
                        - the method below replaces the usual first-step nudge ("a short plan, then code at once"): first
                          describe the finished product as behaviour someone can check, ask about what is unclear, work
                          backwards from that to ordered steps, each with its check, then build and test step by step
                        - the step limit is goal.max_steps (600) instead of the persona's (300)

What the user typed after /goal is the request everywhere else: routing, memory, the final() gate and the progress
checks see it without the command and without the method. The method goes in the worker's task message only, not its
system prompt, so a follow-up that continues the conversation keeps the system prompt the server has cached.

Two wordings (goal.method):
  v1  the method as first written. Live (2026-10-27, Strata, a picture to redraw as SVG): "describe the finished product
      in fine detail first" became 36 steps of measuring the picture to the sub-pixel before GOAL.md was written, and the
      run reached its 35-minute limit with no SVG at all (the plain request had a 0.97 copy by then).
  v2  the same method, plus: describe the end in a few steps (from what you can see, not by measuring everything), make
      the first step of the plan a rough version of the whole deliverable at its path, and keep the best version saved
      after every step, so stopping at any point still leaves something that works. The default since 2026-10-27.

Live, 2026-10-26/27 (Qwen3.8-Flash-Next on Strata, light Jev; 46 runs, 8 tasks, 200 steps, 35-55 min each; the plain
request, v1, v2 and v2 + reminders, two rounds on the picture tasks, one on the code tasks):
  code tasks (rule books, Roman numerals, a CLI app)   mean share of hidden tests: plain 0.94, v1 1.00, v2 1.00,
      v2 + reminders 0.99. The difference is the app, whose request leaves out 7 things the user cares about: every /goal
      run asked one batched question and got 16-17/17, the plain request asked nothing and got 13/17. v1 took 2-5x the
      plain request's time on the tasks every arm passed; v2 about the same as plain (Roman numerals 3.0 min vs 2.5).
  picture tasks (redraw a picture as SVG, rebuild a rendered scene in WebGL)   mean score (0 = no better than a flat
      image): plain 0.25 (delivered 3 of 8 runs), v1 0.28 (2 of 7), v2 0.62 (8 of 8), v2 + reminders 0.64 (6 of 7).
      Picture runs vary a lot run to run (the same arm scored 0 and 0.99 on the same picture); the 3D tasks stayed hard
      for every arm.

The prompt alone does not set the order on every task. Read back from the saved runs (2026-10-27): on code tasks GOAL.md
came at step 2-3 (9-13 on the rulebook, after reading its 18 pages), the question right after, the checklist ticked; on
the four picture tasks GOAL.md came after 17-46 steps of measuring the picture, and the deliverable itself 2-39 steps
after that, with v2 as with v1. So the harness can remind (goal.remind, `Watch`): with no GOAL.md after `goal_by` steps,
the worker is told to write it now; with GOAL.md written but nothing at the deliverable's path `deliver_by` steps
later, to save a rough version there now. Each at most `most` times, `every` steps apart. The deliverable is a file the
request names by its path and that did not exist when the task began (or, failing that, a path on a GOAL.md line that
says "deliverable"); with none, there is no second reminder. Off by default: live they got GOAL.md written at once
(step 5 instead of 47) but did not make the worker save what it improved afterwards (twice it kept a 6-minute rough draft
and worked elsewhere until the time ran out), and they did no better overall than v2 alone (0.64 vs 0.62, fewer runs).

Settings (config.yaml `goal:`):

    goal:
      max_steps: 600   # the lead worker's step limit on a /goal turn
      clarify: true    # the method asks the user about what is unclear before building (false: it decides itself
                       # and writes its assumptions down instead)
      method: v2       # which wording (v1 | v2)
      remind: false    # the harness reminders above (Watch)
      goal_by: 4       # steps without GOAL.md before the first reminder
      deliver_by: 4    # steps after GOAL.md with nothing at the deliverable's path before the first reminder
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# fallbacks only: config.yaml's `goal:` block overrides these (it sets max_steps: 600)
DEFAULTS = {"max_steps": 200, "clarify": True, "method": "v2", "remind": False, "goal_by": 4, "deliver_by": 4}
_COMMAND = re.compile(r"^/goal\b\s*(.*)$", re.DOTALL | re.IGNORECASE)

CLARIFY = ("2. **Ask about what you cannot decide.** If something in the request is unclear, or a choice the user would "
           "care about is not stated (what happens on bad input, a format, a rule with two readings), ask before "
           "building: one ask_user() call with all your questions numbered, each with the default you would pick. Do not "
           "ask what you can find out yourself or what does not matter, and if nothing is unclear, do not ask. Put the "
           "answers into GOAL.md. A question the user leaves to you: use your default and write it down as an "
           "assumption.")
ASSUME = ("2. **Write down what you had to decide.** Where the request is unclear or leaves out a choice the user would "
          "care about, pick the most sensible reading and list it in GOAL.md as an assumption.")

METHODS = {"v1": """

---
Work on this the S.W.T.E.I.M. way: **Start With The End In Mind.** It is a long task, and you have up to {steps} steps.

1. **Describe the finished product first, before you build anything.** In GOAL.md in your working folder, write how the finished thing behaves, as checks someone could run: "the user does X -> Y happens", "if Z -> W". Cover normal use, the edges (empty input, limits, at vs. over a threshold) and errors. Be exact: commands, file names, inputs and outputs, what a picture shows where.
{clarify}
3. **Work backwards from the end.** For each behaviour ask: "for this to happen, what has to be true first?", and again for each answer, until you reach things you can build now. Turned around, that chain is your plan. Write it in GOAL.md as an ordered checklist; each step names the check from step 1 that proves it done.
4. **Build in that order and test as you go.** Run each step's check before moving on and tick it off in GOAL.md. If building shows the end description was wrong, change GOAL.md and note why. When you lose track (a long run, older steps condensed), read GOAL.md again.
5. **Before final(), check the whole end description.** Try every behaviour in GOAL.md for real. Finish when all of them work, or say plainly which do not and why.""",
           "v2": """

---
Work on this the S.W.T.E.I.M. way: **Start With The End In Mind.** It is a long task, and you have up to {steps} steps.

1. **Describe the finished product first, in your first few steps.** In GOAL.md in your working folder, write how the finished thing behaves, as checks someone could run: "the user does X -> Y happens", "if Z -> W". Cover normal use, the edges (empty input, limits, at vs. over a threshold) and errors. Be exact about what the user will see and use (commands, file names, inputs and outputs, what a picture shows where), but write it from the request and a first look: describing the end is not measuring everything about it.
{clarify}
3. **Work backwards from the end.** For each behaviour ask: "for this to happen, what has to be true first?", and again for each answer, until you reach things you can build now. Turned around, that chain is your plan. Write it in GOAL.md as an ordered checklist; each step names the check from step 1 that proves it done. The first step is always a rough version of the whole deliverable, saved where the user asked for it: crude, but it exists and does the main thing.
4. **Build in that order and test as you go.** Improve the deliverable step by step and keep it working: save it every time it gets better, so stopping at any point still leaves the best version so far. Run each step's check before moving on and tick it off in GOAL.md. If building shows the end description was wrong, change GOAL.md and note why. When you lose track (a long run, older steps condensed), read GOAL.md again.
5. **Before final(), check the whole end description.** Try every behaviour in GOAL.md for real. Finish when all of them work, or say plainly which do not and why."""}
METHOD = METHODS["v2"]


def settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULTS, **((raw or {}).get("goal") or {})}


def parse(message: str) -> tuple[bool, str]:
    """(is it a /goal request, the request without the command)."""
    m = _COMMAND.match((message or "").strip())
    return (True, m.group(1).strip()) if m else (False, message)


def method(steps: int, clarify: bool = True, version: str = "v2") -> str:
    """The text added to a /goal task's message, in place of the first-step nudge (an unknown version: v2's)."""
    return METHODS.get(version, METHODS["v2"]).format(steps=steps, clarify=CLARIFY if clarify else ASSUME)


GOAL_NOTE = ("\n\n[Harness note (/goal): {step} steps in, and there is no GOAL.md in your working folder yet. In this way "
             "of working the end comes first: write GOAL.md now, from the request and what you have seen so far. Reading "
             "or measuring more can be steps of its plan.]")
DELIVER_NOTE = ("\n\n[Harness note (/goal): GOAL.md is written, but nothing is saved at {path} yet. Save a rough version "
                "of the whole deliverable there now - crude is fine - then improve it step by step, keeping it saved.]")
# a file path: absolute (C:/..., /...) or with a folder, ending in an extension; quotes, backticks and brackets end it
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|[\\/]|\.{0,2}[\\/]?[\w.-]+[\\/])[^\s'\"`<>|*?()\[\]]*\.[A-Za-z0-9]{1,6}\b")


def _paths(text: str) -> list[str]:
    return [p.rstrip(".,;:") for p in _PATH.findall(text or "")]


class Watch:
    """The reminders on a /goal turn (goal.remind): called after each step's code ran, it returns a note to add to that
    step's output, or "". See the module docstring."""

    def __init__(self, workdir: str | Path, request: str, goal_by: int = 4, deliver_by: int = 4, every: int = 6,
                 most: int = 3):
        self.workdir = Path(workdir)
        self.goal_by, self.deliver_by, self.every, self.most = goal_by, deliver_by, every, most
        # what the request names that is not there yet is what it asks for (an input it names already exists)
        self.named = [p for p in dict.fromkeys(self._resolve(p) for p in _paths(request)) if not p.exists()]
        self.goal_at: int | None = None
        self.told: dict[str, list[int]] = {"goal": [], "deliver": []}

    def _resolve(self, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else self.workdir / q

    def goal_file(self) -> Path | None:
        for folder in [self.workdir] + list(dict.fromkeys(p.parent for p in self.named)):
            if (folder / "GOAL.md").is_file():
                return folder / "GOAL.md"
        return None

    def deliverables(self, goal_md: Path | None) -> list[Path]:
        if self.named:
            return self.named
        try:
            text = goal_md.read_text(encoding="utf-8", errors="replace") if goal_md else ""
        except OSError:
            return []
        found = [self._resolve(p) for line in text.splitlines() if "deliverable" in line.lower() for p in _paths(line)]
        return [p for p in dict.fromkeys(found) if p.name != "GOAL.md"]

    def _due(self, kind: str, step: int, since: int) -> bool:
        told = self.told[kind]
        return step - since >= 0 and len(told) < self.most and (not told or step - told[-1] >= self.every)

    def __call__(self, step: int) -> str:
        goal_md = self.goal_file()
        if goal_md is None:
            if self._due("goal", step, self.goal_by):
                self.told["goal"].append(step)
                return GOAL_NOTE.format(step=step)
            return ""
        if self.goal_at is None:
            self.goal_at = step
        targets = self.deliverables(goal_md)
        if targets and not any(p.exists() for p in targets) and self._due("deliver", step, self.goal_at + self.deliver_by):
            self.told["deliver"].append(step)
            return DELIVER_NOTE.format(path=str(targets[0]).replace("\\", "/"))
        return ""
