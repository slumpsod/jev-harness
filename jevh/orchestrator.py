"""One user turn: route -> gate memory -> pick skills -> suggest collaborators -> run
the worker, serving its request() calls through Jev's approval on the task board.

Hand-offs run in parallel: each approved sub-task gets its own thread (and its own REPL
process); request() is request_async() + wait()."""
from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import sys
from pathlib import Path
import threading
import time
import traceback
import uuid
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from . import goal as goalmod
from . import enhance as enhancemod
from . import settings as user_settings
from . import interject
from . import show_work
from . import light as lightmod
from . import blueprint
from .bus import Board, LimitError, Task
from .config import Config, load_config
from . import light
from .decide import SystemOneClient, SystemOneError, noul
from .errors import Cancelled
from .failures import FailureLog, FailureWatch
from .forge import Forge
from .jev import (CollabDecision, Jev, MemoryDecision, RouteDecision, SkillDecision, TierDecision, ToolDecision,
                  decide_interject)
from .learn import Learner, seen_text, work_log
from .llm import LLM, make_llm, see_image, thinking_level, with_thinking
from . import context as ctxwin
from .lmstudio import gate_for
from .mcp import McpHub
from .memory import Memory
from .personas import Persona, load_learned, load_personas
from .notebook import Notebook
from . import newsroom
from . import calendar
from .review import TASK_DIR, Reviewer
from .skills import load_roster, parse_skill
from .tiers import Tiers, seats, shortlist
from . import training
from .tools import TOOLS, tool_problems
from .tools import nango
from .tools import web as websearch
from .usage import Metered, Usage
from .verify import DELIVERABLE, Verifier, asks_for_secret
from .worker import FIRST_STEP_NUDGE, Worker, WorkerResult, build_system

Event = Callable[[str, dict], None]
RESUMABLE = {"max_steps", "stalled", "error", "cancelled"}
# Progress check (tuned on evals/progress_cases.py, semif): 6/6 stalls caught with 0/8 healthy runs
# interrupted at any threshold 0.3-0.8; "is it stuck?" interrupted a healthy test-fixing run.
# Thinking watch (limits.thinking_watch): while a worker's step is still pure thinking, Jev reads
# the end of it; once it holds an idea code could check, the step is paused and the model is asked
# to test it (its reasoning is kept). ARC bench: a model reasoned 80-100 KB in its head about a rule
# it could have run against the examples in seconds - and read block sizes off printed grids by eye,
# misread a 2x4 as 2x3, and built a wrong theory on it. Only watched once the task has run code
# (there is data in the REPL): advice, writing and planning thinks are never paused.
# evals/thinking_watch_cases.py: 11/11 caught, 0/8 wrong pauses at 0.55 (first wording: 7/9, and it
# let both live misreadings through).
TESTABLE_Q = ("Is `thinking` doing by hand something code could do exactly on the task's data - reading off, "
              "listing or measuring values, positions, sizes or counts, or checking a rule, pattern or "
              "calculation against the data?")
# ...and a think that is searching - theory after theory - rather than checking one idea. When checking,
# "compute this" was answered with code every time (the 8.3-min ARC run: 3/3); when searching, pauses
# were ignored 4 in a row and TESTABLE_Q mostly didn't fire (0.04-0.22 on 28 KB of theorising, and on a
# verbatim loop). Neither question separates the two alone - Qwen's checking is full of "hmm, wait" too
# - but "stuck" minus "checking" > 0.25 pauses the searching the watch let through: tuning 8/8 (1 extra
# pause while checking), held out 2/2 (2 extra); evals/search_cases.py (real thinking, 8 runs).
STUCK_Q = ("Is `thinking` stuck searching for a rule - trying idea after idea - rather than carefully checking "
           "one specific idea against the data?")
CHECKING_Q = "Is `thinking` checking one specific idea step by step against the data?"
# Compaction: which old steps the rest of the task still needs in full (the rest become one-line notes).
# evals/compact_cases.py at 0.8: 11/11 needed kept, 2/15 needless (both superseded test runs); held out
# 5/7 and 1/7 - the two misses were 1-3 line steps whose note already holds all of their code. A
# "will finishing still need what step found or did" wording ran flat (9/11 needed at 8/15 needless).
COMPACT_Q = ("Does `step` hold information that finishing `task` will use again, such as data values, "
             "column or function names, file contents, sources, URLs or a finding about what does or does not work?")
CIRCLES_Q = ("Is `work_log` repeating the same or nearly the same attempt and getting the same result, "
             "without learning anything new?")
STOPPED_NOTE = "[stopped by the user before finishing]"
ELSEWHERE = "elsewhere"   # Harness.origin: written on a device that is not connected (a phone), not on the hub
# A turn the harness never finished (it crashed, or the dashboard was restarted under it) was never remembered, so the next
# turn knew nothing of it: live 2026-10-12, "get REA running on this computer" died at step 42 with a restart, and the
# user's "continue" was answered by explaining the repo again. The next turn now records it first (see _note_cut_off).
CUT_OFF_NOTE = ("[this turn was cut off at step {step} before it finished ({why}): no answer reached the user. Its work "
                "so far is below; \"continue\" picks the task up where it stopped.]")
# a message that only asks to carry on: it resumes the last turn, when that one was cut off (see turn())
CONTINUE_RE = re.compile(r"(?:(?:ok(?:ay)?|yes|yeah|yep|sure|alright|please|now|go ahead( and)?|so)[\s,.!]+)*"
                         r"(?:continue|keep going|go on|carry on|resume|proceed|pick (?:it )?(?:back )?up(?: where you left off)?"
                         r"|finish (?:it|that|up|the task|the job)|keep at it)"
                         r"(?:[\s,]+(?:please|where you left off|from where you (?:stopped|left off)|with (?:it|that|the task)))*"
                         r"[\s.!]*", re.I)


def turn_notes(result: WorkerResult, cap: int = 2000) -> str:
    """What a turn's answer was based on, kept with it in memory: a follow-up like "where did
    you get that?" once saw only the reply (plus a 'Not verified' note) and confessed to making
    up a price it had in fact read off the store's page."""
    log = work_log(result.transcript, cap=cap, answer=result.answer)
    return log or "(no code or tools were run for this reply: it came from the conversation and the model itself)"


SESSION_TURNS = 200   # at most this many of a session's turns are read to find where its assistant last changed

NARRATED_KEPT = 4   # of what workers wrote beside their code, the last N go into the turn's memory record


def _option_list(options: Any) -> list:
    """ask_user's options as a list. A JSON list passed as one string ('["Yes", "No"]') is that list, and any other
    string is one option: iterating it gave a button per character (live 2026-10-22)."""
    if isinstance(options, str):
        try:
            parsed = json.loads(options)
        except ValueError:
            parsed = None
        return parsed if isinstance(parsed, list) else [options] if options.strip() else []
    return list(options or [])


def _shielded(callback: Event) -> Event:
    """Events are for display. A bug in a UI's handler must never stop the work that emitted
    it (seen live: a printer's KeyError failed a long task at step 2)."""
    def safe(kind: str, data: dict) -> None:
        try:
            callback(kind, data)
        except Exception:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
    return safe


class Handles:
    """One task's hand-offs. request_async() returns a handle id the worker's code keeps;
    wait() blocks on one or a list. Unknown handles raise; unfinished ones on timeout come
    back as {"status": "running"} so the worker can do other work and wait again."""

    def __init__(self, start: Callable[..., Future], task: Task, goal: str, requestable: dict[str, str]):
        self._start, self.task, self.goal, self.requestable = start, task, goal, requestable
        self._futs: dict[str, Future] = {}
        self._waited: set[str] = set()
        self._ids = itertools.count(1)

    def start(self, to: str, text: str, inputs: list[str] | None = None) -> str:
        h = f"{self.task.id}.{next(self._ids)}"
        self._futs[h] = self._start(self.task, to, text, list(inputs or []), self.goal, self.requestable)
        return h

    def wait(self, h: str | list[str], timeout: float | None = None) -> dict | list[dict]:
        if isinstance(h, (list, tuple)):
            deadline = None if timeout is None else time.monotonic() + timeout
            return [self.wait(x, None if deadline is None else max(0.0, deadline - time.monotonic()))
                    for x in h]
        if h not in self._futs:
            raise KeyError(f"unknown handle {h!r}; use the value request_async() returned")
        try:
            res = self._futs[h].result(timeout)
        except FutureTimeout:
            return {"status": "running", "answer": "", "artifacts": [], "handle": h}
        self._waited.add(h)
        return res

    def collect_unwaited(self) -> list[dict]:
        out = [f.result() for h, f in self._futs.items() if h not in self._waited]
        self._waited.update(self._futs)
        return out


@dataclass
class TurnResult:
    persona: str
    answer: str
    artifacts: list[str]
    tasks: list[Task]
    trace: list[dict[str, Any]] = field(default_factory=list)
    seconds: float = 0.0
    cancelled: bool = False
    usage: dict[str, Any] = field(default_factory=dict)   # Usage.summary() for this turn
    checkpoint: str | None = None     # the lead task's checkpoint, when the turn can be resumed


LOCATION_NO = "Not now"   # the button beside Share on a location request


IDEAS_FILE = "feature-ideas.md"
IDEAS_HEADER = """# Harness Feature & Improvement Ideas

What the assistants (and you) would like the harness to do better. Any worker may add to it.
Format: a dated line under the right section, newest at the top; never rewrite or remove someone else's entry.

## WANTED — features / tools I'd like to have

## FRICTION — things in the harness I'd like changed

## SPEED-UPS — ideas to make work faster

## REMOVE — things I'd like gone
"""


@dataclass
class PendingQuestion:
    """A worker waiting in ask_user() for the user's reply."""
    id: str
    task_id: int
    persona: str
    question: str
    options: list[str]
    asked: float
    answer: str | None = None
    secret: bool = False     # a password or key: typed hidden, and never echoed into events
    kind: str = "question"   # "location": the dashboard offers a Share button that sends this device's position
    event: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "task_id": self.task_id, "persona": self.persona, "question": self.question,
                "options": self.options, "asked": self.asked, "secret": self.secret, "kind": self.kind}


def parse_location(reply: str) -> dict[str, Any]:
    """The reply to ask_location -> what the worker gets. The dashboard sends {"lat", "lon", "accuracy_m"} as JSON, or
    "unavailable: why"; anything else the user typed is a place, and the Not now button or no reply means no."""
    text = str(reply or "").strip()
    if text == LOCATION_NO:
        return {"shared": False, "why": "the user said not now"}
    if not text or text.startswith("(no answer"):
        return {"shared": False, "why": "the user did not answer"}
    if text.startswith("unavailable:"):
        return {"shared": False, "why": text.partition(":")[2].strip()}
    try:
        data = json.loads(text)
        lat, lon = float(data["lat"]), float(data["lon"])
    except (ValueError, TypeError, KeyError):
        return {"shared": True, "place": text[:300]}
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return {"shared": False, "why": "the device sent an impossible position"}
    accuracy = data.get("accuracy_m")
    return {"shared": True, "lat": round(lat, 5), "lon": round(lon, 5),
            "accuracy_m": round(float(accuracy)) if isinstance(accuracy, (int, float)) else None}


class Harness:
    def __init__(self, cfg: Config | None = None, jev: Jev | None = None,
                 llm_factory: Callable[[Persona], LLM] | None = None, on_event: Event | None = None,
                 session: str | None = None, model_override: str | None = None):
        self.cfg = cfg or load_config()
        self.jev = jev or Jev(self.cfg)
        # a persona, skill or MCP server that can't be used is skipped and listed here, not fatal
        self.load_problems: list[dict] = []
        self.personas = load_personas(self.cfg.personas_dirs, self.load_problems)
        if llm_factory is None and not model_override:
            for name, p in list(self.personas.items()):
                if p.model.get("provider") not in self.cfg.providers:
                    self.load_problems.append({"kind": "persona", "name": name, "path": "", "skipped": True,
                                               "error": f"unknown model provider '{p.model.get('provider')}' "
                                                        f"(providers: {', '.join(self.cfg.providers) or 'none'})"})
                    if len(self.personas) > 1:
                        del self.personas[name]
        if self.cfg.default_persona not in self.personas:
            first = next(iter(self.personas))
            self.load_problems.append({"kind": "persona", "name": self.cfg.default_persona, "path": "", "skipped": True,
                                       "error": f"the default persona isn't available; using {first} instead"})
            self.cfg.default_persona = first
        self.skills_home = self.cfg.skills_dirs[0]    # where learned skills and lessons are written
        # lesson notes: yours (the first skills folder) and any shipped with a skills folder
        self.lesson_dirs = [Path(d) / "_lessons" for d in self.cfg.skills_dirs]
        self.roster = load_roster(self.cfg.skills_dirs, self.lesson_dirs, self.load_problems)
        # a tool a persona lists whose packages the worker's Python lacks: said here, with the command that fixes it,
        # not found out by the worker mid-task (jevh/tools/__init__.py NEEDS)
        self.load_problems += tool_problems({t for p in self.personas.values() for t in p.tools})
        self.memory = Memory(self.cfg.workspace / "memory")
        self.mcp = McpHub(self.cfg.mcp_servers)
        self.project: str | None = None             # the user's project folder, if one is open
        # JEVH_NO_LEARN=1: batch jobs (Pantheon's pipelines) skip the after-turn facts/skill call, which cost
        # ~4 min of thinking per job on Qwen4 and learns nothing worth keeping from a repeated job.
        self.learning = bool(self.cfg.raw.get("learning", True)) and os.environ.get("JEVH_NO_LEARN") != "1"
        self.learn_sync = False                     # tests: learn inline instead of on a thread
        self.session = session or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.session_dir = self.cfg.workspace / "sessions" / self.session
        self.artifacts = self.session_dir / "artifacts"
        self.current: str | None = None
        ui = _shielded(on_event or (lambda kind, data: None))
        # every event also passes the failure watch, which logs what went wrong (and runs the hooks)
        self.failures = FailureLog(self.cfg.workspace / "failures.db")
        self.failure_watch = FailureWatch(
            self.failures, self.cfg.raw.get("failures") or {}, self.session, self._where,
            lambda tid: next((t for t in self.board.tasks if t.id == tid), None),
            lambda step, state, questions: self.jev._ask(step, state, questions), ui, self.cfg.t, self.cfg.root,
            spawn=self._background, audit_llm=self._audit_llm)

        def emit(kind: str, data: dict) -> None:
            ui(kind, data)
            self.failure_watch.on_event(kind, data)
        self.on_event = emit
        self.model_override = model_override
        self.tier_mode = "auto"  # auto (Jev decides) | fast | strong
        self._escalated = False  # the last turn's fast model was replaced by the strong one
        # show the browser tool's window, with Jev's picks outlined (dashboard toggle, CLI /watch)
        self.watch_browser = bool(self.cfg.tools.get("browser_watch")) or os.environ.get("JEVH_BROWSER_HEADED") == "1"
        self.browser_dock = False   # the dashboard sets it: watched browsers run hidden and show in its Browser panel
        self.devices = None         # the dashboard sets it: the user's other computers (jevh/devices/hub.py DeviceHub)
        self.origin: str | None = None   # the computer this turn's message was written on: "here", a device's name, None
        # the factory gets the persona with its model block already resolved for the tier
        self._llm_factory = llm_factory or (lambda p: make_llm(p.model, self.cfg.providers))
        self._llms: dict[str, LLM] = {}
        self._llm_lock = threading.Lock()
        self.board = Board()
        for prov in self.cfg.providers.values():  # surface LM Studio model swaps in the trace
            if prov.get("exclusive") and prov.get("base_url"):
                gate = gate_for(prov["base_url"])
                gate.linger = float(prov.get("swap_linger", gate.linger))
                gate.on_swap = lambda dropped, model, secs: (
                    self.on_event("swap", {"unloaded": dropped, "loaded": model, "seconds": secs}),
                    self._record(kind="swap", model=model, seconds=secs, calls=1))
        self.context_settings = ctxwin.configure(self.cfg)   # context.detect: do the LM Studio gates ask the windows
        self.training = self._open_training()
        self.tool_env = self._tool_env()
        self.verifier = Verifier(self.jev, self.cfg)
        self.usage = Usage(self.cfg.workspace / "usage.db", self.cfg.raw.get("prices"))
        # sessions the user flagged for review, with their notes; a model can judge one (jevh/review.py)
        self.review = Reviewer(self.cfg, self.memory, self.failures, model_override=model_override)
        # the user's own ideas and problems to come back to; nothing in it reaches a worker (jevh/notebook.py)
        self.notebook = Notebook(self.cfg.workspace / "notebook.db")
        self.turn_no = 0
        if session:   # a session picked up again (the dashboard's History tab): its turns go on from where it stopped
            self.turn_no, self.current = self._where_it_stopped()
        self.turns_seen: dict[int, dict[str, Any]] = {}   # turn -> request, answer, lead task's folder (for flag())
        self._tl = threading.local()                 # which turn/task/persona this thread works for
        # a Stop ends the turn's Jev calls in flight (only the turn's: the quick reply and the History tab keep theirs). A
        # thread that never said what it works for - the thinking watch's - is the turn's. Learning's are dropped when a
        # new turn starts: in light mode they are questions to the task's model, and a server may have only the one slot
        self.jev.cancel_for = self._jev_cancel
        self.jev.check_llm = self._check_llm   # light Jev mode: the model its handed-off decisions go to
        self.jev.on_call = lambda step, resp, n: self._record(
            kind="jev", model=resp.model, input_tokens=resp.input_tokens, seconds=resp.latency_s,
            persona=getattr(self._tl, "persona", ""), task=getattr(self._tl, "task", None))
        self.learner = Learner(self.jev, self.memory, self.skills_home, self.cfg.t,
                               lambda kind, data: self.on_event(kind, data))
        # a persona drafted when a request or a learned skill fits none of them (jevh/forge.py)
        self.forge = Forge(self.cfg, self.jev, self.memory, self.skills_home, self.learner._chat,
                           lambda kind, data: self.on_event(kind, data))
        # what Jev reads first: each persona's own skills in use, and the personas in use (jevh/tiers.py)
        self.tiers = Tiers(self.cfg.workspace / "tiers.db", self.cfg.raw.get("tiers"))
        self.forge.tiers = self.tiers
        self._learn_threads: list[threading.Thread] = []
        self._threads_lock = threading.Lock()        # (task threads start spot checks while learning starts)
        self._cancel = threading.Event()             # set by cancel(); every worker of the turn checks it
        self._running = False
        self._workers: set[Worker] = set()           # running workers (their REPLs are killed on cancel)
        self._questions: dict[str, PendingQuestion] = {}
        self._qlock = threading.Lock()
        self._qids = itertools.count(1)
        # messages the user sends while a turn runs (jevh/interject.py)
        self._ilock = threading.Lock()
        self._phase = "idle"                         # idle | preparing (routing, picking) | working | finishing
        self._lead: Worker | None = None             # the running turn's lead worker: it hears the user's messages
        self._lead_task: Task | None = None
        self._early: list[tuple[str, bool]] = []     # corrections (text, replaces) sent before the lead worker exists
        self._queue: list[str] = []                  # requests sent while a turn ran: they run after it
        self._said: list[str] = []                   # this turn's corrections (kept with the turn in memory)
        self._shown: dict[str, tuple[float, int]] = {}   # files an update has shown this turn, as they were (show_work.py)
        self._updates_sent = 0                        # numbers the session's updates/ folders
        self._update_waits: list[threading.Event] = []   # updates waiting for a worker's say()
        self.live_picture = None                      # () -> {"jpeg", "url", ...} of the browser being worked in, if a surface can see it
        self._told: list[str] = []                   # what workers told the user with say() this turn (likewise)
        self._narrated: list[str] = []               # what they wrote beside their code, shown in the chat (likewise)
        self._goal = ""                               # the running turn's message (what a correction is judged against)
        self._swteim = False                          # the running turn came as /goal <request> (jevh/goal.py)
        self.step_limit: int | None = None            # every worker's step limit on this harness (a Blueprint team's)
        self.deadline: float | None = None            # when the next turn's time is up (time.time()); the worker sees it
        self.isolated = False                          # True: every turn starts fresh, no earlier turn carried (a Blueprint
                                                       # team: each worker continued the last one's whole conversation)
        self.team: Any = None                          # its worker's seat at a Blueprint team's board (jevh/team_board.py)
        self._enhanced: str | None = None         # this turn's enhanced request (jevh/enhance.py), None: the user's words

    def _tool_env(self) -> dict[str, str]:
        """What this harness's config tells the tools in a worker's REPL, as environment variables for that REPL (the
        nango tool also gets them when the harness calls it itself: nango.using). They used to be written into the
        process's os.environ, which every Harness in the process shares: the first one's settings stuck for the
        others, and its Nango folder replaced theirs. A variable already set in the environment still wins."""
        env = {}
        for key, name in (("comfy_url", "JEVH_COMFY_URL"), ("comfy_workflows", "JEVH_COMFY_WORKFLOWS"),
                          ("tools_jev", "JEVH_TOOLS_JEV"), ("nango_url", "JEVH_NANGO_URL"),
                          ("nango_writes", "JEVH_NANGO_WRITES")):
            if self.cfg.tools.get(key) and name not in os.environ:
                env[name] = str(self.cfg.tools[key])
        for name, value in (("JEVH_JEV_URL", self.cfg.jev.get("url", "http://127.0.0.1:33001")),
                            ("JEVH_JEV_BACKEND", self.jev.client.backend if isinstance(self.jev.client, SystemOneClient)
                             else self.cfg.jev.get("backend", "semif"))):   # (light Jev: the tools ask the small model too)
            if name not in os.environ:
                env[name] = str(value)
        env["JEVH_NANGO_DIR"] = str(self.cfg.workspace / "nango")   # the key/URL nango.start() keeps
        env.update(newsroom.worker_env(self.cfg))   # where the Newsroom board lives (jevh/newsroom.py)
        env.update(calendar.worker_env(self.cfg))   # where the calendar lives (jevh/calendar.py)
        env.update(blueprint.worker_env(self.cfg))  # where the Blueprint teams live (jevh/blueprint.py)
        env.update(training.worker_env(self.training, self.session))   # its tools' decisions are kept too
        env.update(websearch.search_env(self.cfg.raw.get("search")))   # the web search engine chosen in Settings (always set:
        return env                                                      # a stale JEVH_SEARCH_PROVIDER must not outvote the tab)

    def reload_settings(self) -> None:
        """Start using what the Settings tab just saved (jevh/settings.py): the next model call builds its client from the new
        models, and the next worker's REPL gets the new web search choice. Between turns: a worker already running keeps the
        model client it has."""
        with self._llm_lock:
            self._llms.clear()      # (clients are built from cfg.models when first asked for)
        if hasattr(self.jev, "reload"):   # light Jev on or off (a stand-in Jev in tests may not have it)
            self.jev.reload()
        self.tool_env = self._tool_env()   # (after: the tools ask the backend light Jev uses)
        self._escalated = False

    def set_enhance(self, enabled: Any, persist: bool = True) -> bool:
        """The prompt enhancer's toggle (jevh/enhance.py): on, the next message gets one look from the model the
        worker runs on. `persist` writes it to the workspace's settings.yaml, so the next session starts with it too
        (the dashboard's chip and the CLI's /enhance on|off); `paragon --enhance` sets it for this run only. It changes no
        model and starts nothing, so it is safe while a turn runs - the turn already started keeps its own request.
        -> whether a message will get one look."""
        if persist:
            return user_settings.save_enhance(self.cfg, enabled)   # (SettingsError: nothing written)
        value = str(enabled).strip().lower() in ("on", "true", "1", "yes") if isinstance(enabled, str) else bool(enabled)
        block = self.cfg.raw.get("enhance") if isinstance(self.cfg.raw.get("enhance"), dict) else {}
        self.cfg.raw["enhance"] = {**block, "enabled": value}
        return bool(enhancemod.settings(self.cfg.raw)["enabled"])

    def reload_thinking(self) -> None:
        """A new thinking level (the chat bar's picker): the next model client is built with it. Safe while a turn runs,
        unlike reload_settings: a task already running keeps the client it has; the next task or hand-off gets the new one."""
        with self._llm_lock:
            self._llms.clear()

    def _folders(self) -> dict[str, str]:
        """The places a worker is pointed at (ctx['folders']): `keep`, one folder for the whole workspace that no session
        owns, so a list or a project that goes on over many sessions has a stable place; `ideas`, the harness's ideas
        file (config `ideas_file`), where any worker - in the chat, a Calendar task or a Blueprint team - may add what
        would make the harness better; and `last_session`, the folder of the session worked in most recently before
        this one, where the files of the earlier turns are. Nothing here moves or removes anything: `keep` and the
        ideas file are only made when missing, `last_session` only looked up."""
        out: dict[str, str] = {}
        try:
            keep = self.cfg.workspace / "keep"
            keep.mkdir(parents=True, exist_ok=True)
            out["keep"] = str(keep)
        except OSError:
            pass
        try:
            name = str(self.cfg.raw.get("ideas_file", IDEAS_FILE) or "").strip()
            if name:
                ideas = self.cfg.workspace / name
                if not ideas.exists():
                    ideas.parent.mkdir(parents=True, exist_ok=True)
                    ideas.write_text(IDEAS_HEADER, encoding="utf-8")
                out["ideas"] = str(ideas)
        except OSError:
            pass
        try:
            root = self.cfg.workspace / "sessions"
            best = max((d for d in root.iterdir() if d.is_dir() and d.name != self.session and any(d.iterdir())),
                       key=lambda d: d.stat().st_mtime, default=None)
            if best is not None:
                out["last_session"] = str(best)
        except (OSError, ValueError):
            pass
        return out

    def _nango_summary(self, loud: bool = False) -> str:
        """The accounts line; `loud` (the worker's own note) adds a warning for accounts that need reconnecting."""
        with nango.using(self.tool_env):
            line = nango.summary()
            warn = nango.attention() if loud else ""
        return f"{line} {warn}" if warn else line

    def _where_it_stopped(self) -> tuple[int, str | None]:
        """(the last turn number this session used, the assistant that answered last). A turn that crashed left a task
        folder but no remembered turn, so both are looked at: a new turn must not write into an old turn's folder."""
        folders = [int(m[1]) for d in (self.session_dir.iterdir() if self.session_dir.is_dir() else [])
                   if (m := TASK_DIR.match(d.name))]
        remembered = self.memory.session_turns(self.session, 10 ** 6)
        persona = remembered[-1].persona if remembered else None
        return max(folders + [len(remembered)]), persona if persona in self.personas else None

    # -- public ----------------------------------------------------------------------
    def problems(self) -> list[dict]:
        """Add-ons that were skipped: personas, skills, and MCP servers that failed to start."""
        return self.load_problems + [{"kind": "mcp", "name": n, "path": "", "error": e, "skipped": True}
                                     for n, e in self.mcp.errors.items()]

    def turn(self, message: str, force: str | None = None, resume: dict | None = None,
             model: dict | None = None) -> TurnResult:
        if resume is None:
            last = self._note_cut_off()
            if last is not None and CONTINUE_RE.fullmatch(message.strip()):
                # "continue" after a turn that was cut off: that task, from its checkpoint (conversation, files, REPL
                # variables), not a new turn that never saw it
                self.on_event("resuming", {"task": last["task_text"].split("\n\n(In your REPL:")[0][:300],
                                           "persona": last["persona"], "step": last.get("step")})
                return self.resume(last["path"])
        swteim, message = goalmod.parse(message) if resume is None else (False, message)
        star, message = (False, message) if resume is not None else enhancemod.skip_prefix(message)
        self.learner.cancel.set()               # background learning yields the model to this turn
        self.turn_no += 1
        self._tl.turn, self._tl.persona, self._tl.task, self._tl.kind = self.turn_no, "", None, "llm"
        if self.training is not None:
            self.training.turn_start(self.session, self.turn_no, message)
        self._cancel = threading.Event()
        with self._ilock:
            self._phase, self._lead, self._lead_task, self._early, self._said = "preparing", None, None, [], []
            self._told, self._narrated = [], []
            self._shown, self._update_waits = {}, []
            self._goal = message
        self._swteim = swteim
        if swteim:
            self.on_event("goal", {"steps": goalmod.settings(self.cfg.raw)["max_steps"]})
        self._running = True
        try:
            # jevh/enhance.py: one look at the message by the model this turn's worker runs on, before the worker
            # starts (and before its first request, so the side call costs the worker nothing it had cached; a Stop
            # during its questions ends the turn as a stop). A `*` before the message, a /command and a resumed task
            # skip it; a message sent while a turn runs never comes here at all (jevh/interject.py).
            self._enhanced = None   # (never the last turn's rewrite: a `*` message or a resume skips the look)
            if resume is None and not star:
                self._enhanced = self._enhance(message)
            return self._turn(message, force, resume, model)
        finally:
            self._running = False
            with self._ilock:   # a message that never reached the task is the next request, in the order it came
                left, self._early = [t for t, _ in self._early], []
                self._phase, self._lead, self._lead_task = "idle", None, None
                self._queue[0:0] = left
            if left:
                self.on_event("queued", {"texts": left, "late": True, "queue": list(self._queue)})

    def _enhance(self, message: str) -> str | None:
        """One look at the message by the model this turn's worker runs on (jevh/enhance.py). -> the text the worker
        works to, or None when the enhancer passes, fails or is stopped: the user's own words are then what it works
        to. Routing, skills, tools, memory, history and the final() gate keep the user's words whatever it says.
        "ask": the questions go to the user one at a time, the way ask_user asks them, and their answers join the
        request as their own words (the enhancer is not asked again)."""
        s = enhancemod.settings(self.cfg.raw)
        if not s["enabled"]:
            return None
        reason = enhancemod.stands_down(message)
        if reason:
            return None
        persona = (self.personas.get(getattr(self._tl, "persona", None) or self.current or self.cfg.default_persona)
                   or self.personas[self.cfg.default_persona])
        recent = self.memory.recent_text(self.session, 3)
        # the memory notes worth showing it: the candidates the worker would be offered, narrowed by shared words
        cands = self.memory.candidates(persona.name, self.cfg.lim("memory_candidates_own"),
                                        self.cfg.lim("memory_candidates_shared"), message,
                                        self.cfg.lim("memory_search"), self.cfg.lim("memory_facts"))
        near = shortlist(message, {str(i): c for i, c in enumerate(cands)},
                         min(4, self.cfg.lim("max_memory_chunks")))
        snippets = [cands[int(i)] for i in near if cands[int(i)] not in recent]
        try:
            out = enhancemod.enhance(self._check_llm(), message, recent, snippets, persona, s=s,
                                     cancel=self._jev_cancel())
        except Exception as e:  # noqa: BLE001 - the enhancer never decides the turn: the user's own words do
            self.on_event("enhance_error", {"error": f"{type(e).__name__}: {e}"[:200]})
            return None
        if not out or out.get("action") not in ("rewrite", "ask"):
            return None
        text = str(out.get("text") or "").strip()
        if out["action"] == "ask":
            answers = []
            for q in out["questions"]:
                try:
                    answer = self._ask_enhance(q["q"], q["options"], persona.name)
                except Cancelled:
                    return None   # (the Stop: the turn ends as a stop, run_task sees the cancel flag it set)
                answers.append((q["q"], answer))
            text = enhancemod.joined(message, answers, text)
        self.on_event("enhanced", {"original": message, "text": text, "why": out.get("why") or "",
                                   "action": out["action"], "questions": out["questions"],
                                   "model": out.get("model", "")})
        return text or None

    def _ask_enhance(self, question: str, options: list | None, persona_name: str) -> str:
        """One of the enhancer's questions (jevh/enhance.py), asked the way a worker's ask_user asks: the chat shows
        it with its option buttons, the CLI prints it, and the user's answer (typed or chosen) comes back."""
        q = PendingQuestion(f"q{next(self._qids)}", 0, persona_name, str(question).strip(),
                            [str(o) for o in _option_list(options)][:8], time.time())
        return self._await(q, None)

    def _turn(self, message: str, force: str | None, resume: dict | None = None,
              model: dict | None = None) -> TurnResult:
        started = time.time()
        self.jev.trace = []
        self.board = Board(self.cfg.lim("max_depth"), self.cfg.lim("max_tasks_per_turn"))
        recent = self.memory.recent_text(self.session)
        if force:
            if force not in self.personas:
                raise KeyError(f"unknown persona '{force}'")
            route = RouteDecision(force, 1.0, {}, None, "forced by user")
            if recent:
                follows, cont, rep = self._safe("follow_up", lambda: self.jev.follow_up(message, recent),
                                                (False, None, None))
                route.follows, route.continues, route.replies = follows, cont, rep
        elif lightmod.no_jev(self.jev.light) and recent and self.current in self.personas:
            # no Jev: the task's model would answer this as a call beside its own conversation, and on a one-slot server
            # (Strata) that costs the follow-up the cache of everything said so far. The session's assistant carries on
            route = RouteDecision(self.current, 1.0, {}, None, "no Jev: a follow-up stays with the session's assistant")
            route.follows = True
        else:
            first, back = self._persona_shelves()
            docs = self.tiers.persona_docs(back, self.roster) if back else None
            route = self._safe("route", lambda: self.jev.route_tiered(message, first, back, self.current, recent, docs),
                               RouteDecision(self.current or self.cfg.default_persona, 0.0, {}, None, "jev unavailable"))
        self.on_event("route", {"decision": route})
        root = self.board.open(None, "user", route.persona, message)
        if self._enhanced:   # jevh/enhance.py: the worker works to this; text/current keep what the user typed
            root.enhanced = self._enhanced
        if recent and self.cfg.lim("follow_always") and not route.follows:
            # every turn carries the last ones (limits.follow_always). Live 2026-10-22, light Jev: "could you also give
            # me unlimited coins? but yeah go ahead and continue" was read as a new topic, and the worker, with none of
            # the game it had been modding in front of it, went off to start Docker. A new topic only costs the
            # worker a couple of turns it can ignore.
            route.follows, route.reason = True, f"{route.reason}; follows (every turn carries the last ones)"
        if resume or self.isolated:  # continuing an interrupted task: its own conversation is the context; a team's
            route.follows = False      # worker starts fresh (it gets what the team hands it, not the last worker's chat)
        if route.follows:  # the exchange this answers goes along as real context, not via the memory gate
            root.history = [(t.user, t.assistant, t.notes) for t in self._history_turns(route.persona)]
            root.jev_turns = self.cfg.lim("jev_turns")
        result = self.run_task(root, goal=message, allow_collab=True, resume=resume, model=model)
        cancelled = root.status == "cancelled"
        if root.status == "done":  # a crashed turn's error text must not become "memory"
            self._remember(route.persona, message, result.answer, turn_notes(result) + self._said_notes())
            learn = self.learning and result.stopped in ("final", "plain")
            # the catch-all persona ended up with it (the router's confidence in the catch-all says nothing: it
            # is the persona everything lands on): Jev decides, after the turn, whether any assistant is for it
            check_fit = self.forge.enabled and not force and route.persona == self.cfg.default_persona
            if learn or check_fit:
                self._learn(route.persona, message, result, learn, check_fit)
        elif cancelled:  # kept, so a redirect ("no, just the USPS part") has the request as context
            self._remember(route.persona, message, STOPPED_NOTE, self._said_notes().strip())
        self.current = route.persona
        if self.training is not None:
            self.training.turn_end(self.session, self.turn_no, route.persona, result.answer,
                                   "cancelled" if cancelled else str(result.stopped), int(result.steps or 0))
        self.turns_seen[self.turn_no] = {   # what flag() needs to log this turn as wrong later
            "request": message, "answer": result.answer, "persona": route.persona, "task": root.id,
            "artifacts": list(result.artifacts), "workdir": str(root.checkpoint.parent) if root.checkpoint else "",
            "model": self.failure_watch._models.get((self.turn_no, root.id), "")}
        for old in [k for k in self.turns_seen if k <= self.turn_no - 200]:
            del self.turns_seen[old]
        return TurnResult(route.persona, result.answer, result.artifacts, self.board.tasks,
                          list(self.jev.trace), time.time() - started, cancelled, self._turn_usage(),
                          str(root.checkpoint) if (cancelled or result.stopped in RESUMABLE) and root.checkpoint
                          else None)

    def _remember(self, persona: str, user: str, assistant: str, notes: str) -> None:
        """Keep the turn in memory. The work is done by now: a store that fails (memory.db locked by the other
        dashboard for longer than its timeout, a full disk) is reported, and the user still gets the answer."""
        try:
            self.memory.append(persona, user, assistant, self.session, notes)
        except Exception as e:  # noqa: BLE001 - bookkeeping must never cost the user a finished answer
            self.on_event("memory_error", {"error": f"the turn was not saved to memory: {type(e).__name__}: {e}"[:300]})

    def _turn_usage(self) -> dict[str, Any]:
        """This turn's usage totals, or {} when usage.db can't be read right now (the same reasoning as _remember)."""
        try:
            return self.usage.summary(self.session, self.turn_no)
        except Exception:  # noqa: BLE001
            return {}

    # -- resume ----------------------------------------------------------------------
    def _last_cut_off(self) -> dict[str, Any] | None:
        """This session's last turn, when its lead task was cut off (stopped, step limit, stalled, crashed, or the harness
        restarted under it) and not taken up since: its checkpoint, with "path"."""
        last = None
        for d in self.session_dir.iterdir() if self.session_dir.is_dir() else []:
            m = TASK_DIR.match(d.name)
            if m and m[2] == "1" and (last is None or int(m[1]) > last[0]):
                last = (int(m[1]), d)
        ck = last[1] / "checkpoint.json" if last else None
        try:
            data = json.loads(ck.read_text(encoding="utf-8")) if ck and ck.is_file() else None
        except (OSError, ValueError):
            return None
        if not data or data.get("resumed_by") or (data.get("finished") and data.get("stopped") not in RESUMABLE):
            return None
        return {**data, "path": str(ck)}

    def _previous_folder(self, turn_no: int, persona: str) -> Path | None:
        """The lead task folder of the session's turn before `turn_no`, when the same assistant did it (Worker.carry_from)."""
        best = None
        for d in self.session_dir.iterdir() if self.session_dir.is_dir() else []:
            m = TASK_DIR.match(d.name)
            if m and m[2] == "1" and int(m[1]) < turn_no and (best is None or int(m[1]) > best[0]):
                best = (int(m[1]), d, m[3])
        return best[1] if best and best[2] == persona else None

    def _history_turns(self, persona: str) -> list:
        """The turns a follow-up carries as conversation. With limits.session_context, every turn of this session since
        the assistant last changed (the same assistant's conversation continues from its checkpoint; these are what it
        falls back on, and what the memory gate leaves out as already said); else the last follow_turns."""
        if not self.cfg.lim("session_context"):
            return self.memory.session_turns(self.session, self.cfg.lim("follow_turns"))
        turns = self.memory.session_turns(self.session, SESSION_TURNS)
        same = []
        for t in reversed(turns):
            if t.persona != persona:
                break
            same.append(t)
        # another assistant had the last turn: what it said is still what this message answers
        return same[::-1] or turns[-self.cfg.lim("follow_turns"):]

    @staticmethod
    def _read_checkpoint(path: Path) -> dict | None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("messages") else None

    def _note_cut_off(self) -> dict[str, Any] | None:
        """The last turn when it was cut off (_last_cut_off). One that never finished at all (a crash, a restart) was
        never remembered: it is remembered now, with what it had done, so the conversation the next turn sees has it."""
        last = self._last_cut_off()
        if last is None or last.get("noted"):
            return last
        request = last.get("task_text", "").split("\n\n(In your REPL:")[0].split(FIRST_STEP_NUDGE)[0]
        remembered = self.memory.session_turns(self.session, 1)   # (stopped, step limit: remembered when they ended)
        if not (remembered and remembered[-1].user.strip()[:200] == request.strip()[:200]):
            msgs = last.get("messages") or []
            done = work_log([{"role": "system", "content": ""}, *msgs], cap=2000) if msgs else ""
            why = last.get("stopped") or "the harness stopped or restarted while it ran"
            self._remember(last.get("persona") or self.cfg.default_persona, request,
                           CUT_OFF_NOTE.format(step=last.get("step") or 0, why=why), done or "(nothing was run yet)")
        try:   # (once: the next turn must not remember it again)
            ck = Path(last["path"])
            saved = {k: v for k, v in last.items() if k != "path"}
            tmp = ck.with_suffix(".tmp")
            tmp.write_text(json.dumps({**saved, "noted": True}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, ck)
        except OSError:
            pass
        return last

    def resumable(self, limit: int = 10) -> list[dict[str, Any]]:
        """Interrupted lead tasks (stopped, step limit, stalled, crashed or harness restarted), newest first."""
        out = []
        for ck in sorted((self.cfg.workspace / "sessions").glob("*/*/checkpoint.json"),
                         key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(ck.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("finished") and data.get("stopped") not in RESUMABLE:
                continue
            if data.get("resumed_by"):
                continue
            task = data.get("task_text", "").split("\n\n(In your REPL:")[0]
            out.append({"path": str(ck), "persona": data.get("persona"), "task": task[:300], "step": data.get("step"),
                        "stopped": data.get("stopped") or "interrupted", "saved": data.get("saved")})
            if len(out) >= limit:
                break
        return out

    def resume(self, path: str | None = None) -> TurnResult:
        """Continue an interrupted task in its own working folder (files intact, REPL fresh)."""
        if path is None:
            found = self.resumable(1)
            if not found:
                raise LookupError("nothing to resume")
            path = found[0]["path"]
        ck = Path(path)
        data = json.loads(ck.read_text(encoding="utf-8"))
        task = data.get("task_text", "").split("\n\n(In your REPL:")[0]
        result = self.turn(task, force=data["persona"], resume=data)
        own = result.tasks[0].checkpoint if result.tasks else None
        # A run resumed in its own folder (every checkpoint that names its workdir) saves its checkpoint over this one,
        # and that save is what says whether it can be resumed again. Writing the old conversation back over it (as this
        # did) threw away everything the resumed run did, and its "resumed_by" hid the task from resumable(): one that
        # hit the step limit a second time could not be continued. Only a checkpoint the run left behind (one from before
        # tasks kept their folder) is marked as taken over, so it isn't offered twice.
        if own is None or Path(own).resolve() != ck.resolve():
            try:
                data["resumed_by"] = self.session
                tmp = ck.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, ck)
            except OSError:
                pass
        return result

    # -- stop / ask ------------------------------------------------------------------
    def cancel(self) -> bool:
        """Stop the running turn: every worker (hand-offs too) stops at its next check, a model
        reply in progress is cut off, running REPL code (and a browser it opened) is killed, and
        anyone waiting in ask_user() is released. Returns False when nothing was running."""
        if self._cancel.is_set() or not self._running:
            return False
        self._cancel.set()
        with self._ilock:   # Stop means stop: what was queued behind this turn goes too (the event hands it back)
            dropped, self._queue, self._early = [t for t, _ in self._early] + self._queue, [], []
        self.on_event("cancel", {"workers": len(self._workers), "dropped": dropped})  # first: the stop is often done before the kills return
        for w in list(self._workers):
            if w.repl is not None:
                w.repl.close(kill=True)
        with self._qlock:
            waiting = list(self._questions.values())
        for q in waiting:
            q.event.set()
        return True

    # -- messages sent while a turn runs (jevh/interject.py, docs/architecture/16-interjection.md) -------
    def queued(self) -> list[str]:
        """Requests sent while a turn ran, in order: each runs as its own turn once this one is over."""
        with self._ilock:
            return list(self._queue)

    def take_queued(self) -> str | None:
        """The next queued request (removed), or None. Whoever runs turns calls this when one ends."""
        with self._ilock:
            return self._queue.pop(0) if self._queue else None

    def enqueue(self, text: str) -> None:
        """Queue a request for after the current turn, for a surface that finds itself between two turns."""
        with self._ilock:
            self._queue.append(text)
        self.on_event("queued", {"texts": [text], "queue": self.queued()})

    def status(self) -> dict[str, Any] | None:
        """What the running turn is doing right now, or None when idle (interject.status_line words it)."""
        with self._ilock:
            phase, w = self._phase, self._lead
        if phase == "idle":
            return None
        if phase != "working" or w is None:
            doing = ("getting ready: choosing the assistant, skills and tools" if phase == "preparing"
                     else "finishing up: collecting its answer")
            return {"persona": None, "step": 0, "max_steps": 0, "doing": doing, "seconds": 0.0, "corrections": [],
                    "pending": False}
        return w.status()

    def _said_notes(self) -> str:
        """What the user added while the turn ran, and what the assistant told them meanwhile (say()), for its memory
        record ("what did I tell you earlier?")."""
        out = ""
        if self._said:
            out += "\n[While this ran, the user also said: " + " | ".join(f'"{s[:300]}"' for s in self._said) + "]"
        if self._told:
            out += "\n[Told the user while working: " + " | ".join(f'"{s[:300]}"' for s in self._told) + "]"
        if self._narrated:   # (the last few: a long task writes something beside most of its steps)
            out += "\n[Said while working: " + " | ".join(
                f'"{s[:300]}"' for s in self._narrated[-NARRATED_KEPT:]) + "]"
        return out

    def _say(self, task: Task, persona: Persona, text: str, files: list[str] | None = None) -> None:
        """A worker's say(): a message for the user's chat now, while its task goes on (live 2026-10-12: asked "are you
        running it on bilbo or on the hub?" mid-task, the worker could answer only in its thinking and its last reply),
        with any files it sends along (already in the artifact store: repl/server.py say)."""
        text, files = str(text or "").strip()[:4000], [str(f) for f in files or []]
        if not text and not files:
            return
        names = ", ".join(Path(f).name for f in files)
        self._told.append(text + (f" (sent: {names})" if names else ""))
        for f in files:   # (it has seen this one: an update doesn't send it again unless it changes)
            self._mark_shown(Path(f))
        self.on_event("say", {"task": task, "persona": persona.name, "text": text, "files": files})
        self._update_heard()

    def _mark_shown(self, p: Path) -> None:
        with contextlib.suppress(OSError):
            st = p.stat()
            with self._ilock:
                self._shown[str(p.resolve())] = (st.st_mtime, st.st_size)
                self._shown[f"{p.name}|{st.st_size}"] = (0.0, 0)   # (its twin in the worker's folder is the same file)

    def _update_heard(self) -> None:
        """A worker told the user something: whoever waits for its answer to "how's it going?" needs no quick reply."""
        with self._ilock:
            waits, self._update_waits = self._update_waits, []
        for ev in waits:
            ev.set()

    def _show_work(self, limit: int) -> list[str]:
        """What the running task has made so far, as files the chat can show (jevh/show_work.py). No model is involved."""
        with self._ilock:
            workers, shown = list(self._workers), dict(self._shown)
            self._updates_sent += 1
            folder = self.session_dir / "updates" / f"u{self.turn_no}-{self._updates_sent}"
        if not workers:
            return []
        since = min(w.started for w in workers)
        named = [p for w in workers for p in show_work.named_in(w.named_files(), Path(w.workdir))]
        found = show_work.gather([Path(self.artifacts), *(Path(w.workdir) for w in workers)], named, since, shown, limit,
                                 store=Path(self.artifacts))
        files = show_work.take(found, folder, Path(self.session_dir), Path(self.artifacts))
        for p in found:
            self._mark_shown(p)
        for w in workers:   # (the worker's note is written when it next calls the model: live, it sent these again)
            w.just_shown = [p.name for p in files]
        picture = self._browser_picture(workers, folder)
        return ([picture] if picture else []) + [str(p) for p in files]

    def _browser_picture(self, workers: list[Worker], folder: Path) -> str | None:
        """The page a working worker has open, if a surface can see that browser (the dashboard's dock). Only for a worker
        whose code used the browser: a session keeps its browser open between turns, on what an earlier task left there."""
        take = self.live_picture
        if take is None or not any("browser." in text for w in workers for text in w.named_files()):
            return None
        try:
            frame = take()
            if not frame or not frame.get("jpeg") or str(frame.get("url") or "").startswith("about:"):
                return None
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / "browser-now.jpg"
            dest.write_bytes(frame["jpeg"])
            return str(dest)
        except Exception:  # noqa: BLE001 - mid-navigation, or the browser just closed: the files still go
            return None

    def _ask_workers(self, question: str) -> threading.Event | None:
        """Tell the workers that can act on it that the user asked for an update: not one waiting on a hand-off (it can't hear
        until that ends, when the news is old). None: nobody can answer."""
        with self._ilock:
            workers = list(self._workers)
        waiting = {w.parent_id for w in workers}
        asked = [w.ask_update(question) for w in workers if w.task_id not in waiting]
        if not any(asked):
            return None
        ev = threading.Event()
        with self._ilock:
            self._update_waits.append(ev)
        return ev

    def interject(self, text: str, kind: str | None = None) -> dict[str, Any]:
        """A message the user sent while a turn runs. By default it is added to the running task's prompt, except a
        question about progress (Jev tells), which is answered on the side. `kind`: "correction" | "status" |
        "separate" | "stop", or None to let a /command in the text, else Jev, decide - Jev never picks separate or
        stop: queueing and stopping are the /queue and /stop commands. Returns {"outcome": ..., "kind": ...}:
          idle       nothing is running: send it as an ordinary message
          corrected  the lead worker hears it: a model reply in progress is cut and asked for again with it
          status     a question about progress: "answer" is the instant line. A "work" event then brings the files made so
                     far, the worker sends its work with its next step (a "say" event), and if it can't within
                     interject.worker_wait the task's model answers as an "aside" event (source "worker": it did)
          queued     (/queue, or a message that arrived after the task was done) another request: it runs as the
                     next turn
          stopped    (/stop) the turn was stopped
        The "interject" event carries the same, for the dashboard."""
        cfg = interject.settings(self.cfg.raw)
        command, body = interject.parse(text)
        text = body if command else str(text or "").strip()
        kind = kind or command
        if not self._running:
            return {"outcome": "idle", "text": text}
        if not cfg["enabled"]:
            return {"outcome": "refused", "text": text, "reason": "interject.enabled is false"}
        if not text and kind not in ("stop", "status"):
            return {"outcome": "empty", "text": text}
        st = self.status() or {}
        probs: dict[str, float] = {}
        if kind is None:
            if cfg["classify"]:
                with self._ilock:   # (read once: the turn ending on its thread sets it to None between two reads)
                    lead_task, goal = self._lead_task, self._goal
                task = lead_task.current if lead_task is not None else goal
                # the page shows the message now, before it is sorted (that asks a model, which may be busy)
                self.on_event("interject_pending", {"text": text, "turn": self.turn_no})
                probs = self._classify_soon(text, task, st.get("doing", ""), float(cfg["classify_timeout"]))
                kind = decide_interject(probs, self.cfg.t("interject_status"))
            else:
                kind = "correction"
        out: dict[str, Any] = {"outcome": "", "kind": kind, "text": text, "probs": probs}
        if kind == "stop":
            self.cancel()
            out["outcome"] = "stopped"
        elif kind == "separate":
            with self._ilock:
                self._queue.append(text)
                out.update(outcome="queued", queue=list(self._queue))
        elif kind == "status":
            out.update(outcome="status", answer=interject.status_line(st, len(self.queued())),
                       aside=bool(cfg["aside_model"] or cfg["ask_worker"]))   # (the task's own answer follows)
        else:
            # a clear swap ("check my calendar instead") replaces the request; anything else adds to it
            replaces = bool(probs) and probs.get("replace", 0.0) >= self.cfg.t("interject_replace")
            out["replaces"] = replaces
            out["outcome"] = self._correct(text, bool(cfg["redirect"]), replaces)
            out["queue"] = self.queued()
        out["turn"] = self.turn_no
        self.on_event("interject", dict(out))
        if kind == "status":
            self._update_async(text or "What is going on right now?", cfg)
        return out

    def _classify_soon(self, text: str, task: str, doing: str, timeout: float) -> dict[str, float]:
        """Jev's sort of a message sent mid-task, or {} (it is then added to the task, the forgiving default) when it
        takes longer than `timeout` seconds: the model asked may be busy with the very task, or with a team, and the
        message would wait unseen behind it. A late answer is dropped."""
        got: dict[str, Any] = {}
        done = threading.Event()

        def ask() -> None:
            got["probs"] = self._safe("interject", lambda: self.jev.interject_kind(text, task, doing), {})
            done.set()
        threading.Thread(target=ask, name="interject-sort", daemon=True).start()
        if not done.wait(max(0.5, timeout)):
            self.on_event("interject_slow", {"seconds": timeout})
            return {}
        return got.get("probs") or {}

    def _correct(self, text: str, redirect: bool, replaces: bool = False) -> str:
        """Give the lead worker a correction. Before it exists the message waits for it; once it is done there is
        no task left to correct, so the message becomes the next request."""
        with self._ilock:
            phase, w = self._phase, self._lead
            if phase == "preparing":
                self._early.append((text, replaces))
                return "corrected"
            if phase != "working" or w is None:
                self._queue.append(text)
                return "queued"
        w.steer(text, abort=redirect, replaces=replaces)
        return "corrected"

    def aside(self, question: str) -> dict[str, Any]:
        """The quick reply: the task's own model answers a question about the running task from what the worker
        has done so far, on a copy of it, while the worker carries on. Blocks for the reply (it is a model
        call): use _aside_async from a surface. Always returns an answer: if the model cannot give one (no
        worker yet, an error, it spent its budget thinking) the instant status line is what comes back."""
        st = self.status()
        if st is None:
            return {"answer": "Nothing is running.", "source": "none"}
        quick = interject.status_line(st, len(self.queued()))
        cfg = interject.settings(self.cfg.raw)
        with self._ilock:
            w, task = self._lead, self._lead_task
        if not cfg["aside_model"] or w is None or task is None:
            return {"answer": quick, "source": "state"}
        mode = cfg["aside_context"] if cfg["aside_context"] in ("digest", "full") else "digest"
        started = time.time()
        try:
            messages = interject.aside_messages(mode, w.persona.name, task.current, st["doing"], question,
                                                w.digest(), w.snapshot())
            tools = w.tool_schemas() if mode == "full" else None
            out = w.llm.chat(messages, cancel=self._cancel, **({"tools": tools} if tools else {}),
                             body_extra={"max_tokens": int(cfg["aside_max_tokens"]), **(cfg.get("aside_extra") or {})})
        except Cancelled:
            return {"answer": quick, "source": "state", "error": "stopped"}
        except Exception as e:  # noqa: BLE001 - a quick reply must never become a second problem
            return {"answer": quick, "source": "state", "error": f"{type(e).__name__}: {e}"[:200]}
        answer = (out.text or "").strip()
        if not answer:
            return {"answer": quick, "source": "state", "error": "the model gave no answer (spent its budget thinking?)",
                    "seconds": round(time.time() - started, 1), "context": mode}
        return {"answer": answer, "source": "model", "seconds": round(time.time() - started, 1), "context": mode,
                "input_tokens": out.input_tokens, "output_tokens": out.output_tokens}

    def _update_async(self, question: str, cfg: dict[str, Any]) -> None:
        """Answer "how's it going?" with the work: the files so far at once, then the worker's own say() with its next step.
        The quick reply is what's left for when the worker can't answer in time: on a server with one slot (Strata) any side
        call costs the task its prompt cache, and a worker's own step costs only the new tokens."""
        turn_no = self.turn_no
        with self._ilock:
            lead, task = self._lead, self._lead_task

        def run() -> None:
            self._tl.turn, self._tl.persona, self._tl.task, self._tl.kind = (
                turn_no, lead.persona.name if lead else "", task.id if task else None, "aside")
            waiter = self._ask_workers(question) if cfg["ask_worker"] else None   # (first: the picture can take seconds)
            if cfg["show_work"]:
                try:
                    files = self._show_work(int(cfg["show_files"]))
                except Exception as e:  # noqa: BLE001 - an answer without files is still an answer
                    files = []
                    self.on_event("work", {"turn": turn_no, "files": [], "error": f"{type(e).__name__}: {e}"[:200]})
                if files:
                    self.on_event("work", {"turn": turn_no, "question": question, "files": files})
            if waiter is not None and self._worker_answers(waiter, turn_no, float(cfg["worker_wait"])):
                self.on_event("aside", {"question": question, "turn": turn_no, "answer": "", "source": "worker"})
            elif cfg["aside_model"]:
                res = self.aside(question)
                self.on_event("aside", {"question": question, "turn": turn_no, **res})
            elif waiter is not None:   # (nothing else will answer: the dashboard stops saying one is coming)
                self.on_event("aside", {"question": question, "turn": turn_no, "answer": "", "source": "none"})
        threading.Thread(target=run, name="update", daemon=True).start()

    def _worker_answers(self, heard: threading.Event, turn_no: int, wait: float) -> bool:
        """Wait for a worker's answer to the update note. The turn ending counts: its answer is on the way."""
        end = time.time() + max(wait, 0.0)
        while not heard.wait(0.2):
            with self._ilock:
                phase = self._phase
            if self.turn_no != turn_no or not self._running or self._cancel.is_set() or phase in ("idle", "finishing"):
                return True
            if time.time() >= end:
                with self._ilock:
                    if heard in self._update_waits:
                        self._update_waits.remove(heard)
                return False
        return True

    def pending_questions(self) -> list[dict[str, Any]]:
        with self._qlock:
            return [q.public() for q in self._questions.values()]

    def answer(self, qid: str, text: str) -> bool:
        with self._qlock:
            q = self._questions.get(qid)
        if q is None:
            return False
        q.answer = str(text)
        q.event.set()
        return True

    def _ask_location(self, task: Task, persona: Persona, why: str) -> dict[str, Any]:
        """A worker's ask_location(): a question whose answer is this device's position, sent only when the user taps
        Share (the page's shareLocation). The position goes to the worker, not into the turn's events."""
        return parse_location(self._ask_user(task, persona, f"Can I use your location? {str(why).strip()}".strip(),
                                             [LOCATION_NO], kind="location"))

    def _ask_user(self, task: Task, persona: Persona, question: str, options: list | None,
                  secret: bool = False, kind: str = "question") -> str:
        # a free-text question that asks for a password or key is asked hidden whatever the worker passed: the
        # answer would otherwise sit in the transcript, memory and logs (buttons: an approval, left alone)
        options = _option_list(options)
        secret = bool(secret) or (not options and asks_for_secret(str(question)))
        q = PendingQuestion(f"q{next(self._qids)}", task.id, persona.name, str(question).strip(),
                            [] if secret else [str(o) for o in options][:8], time.time(), secret=bool(secret), kind=kind)
        return self._await(q, task, kind)

    def _await(self, q: PendingQuestion, task: Task | None, kind: str = "question") -> str:
        """Wait for the user's answer to one question, and tell both interfaces about it. A question the enhancer
        asks (jevh/enhance.py) has no task yet: its task is None, and the turn's own question still reaches the chat
        and the CLI the way ask_user's do."""
        with self._qlock:
            self._questions[q.id] = q
        self.on_event("question", {"task": task, "question": q.public()})
        deadline = time.monotonic() + self.cfg.lim("ask_timeout")
        try:
            while not q.event.wait(0.5):
                if time.monotonic() > deadline:
                    break
        finally:
            with self._qlock:
                self._questions.pop(q.id, None)
        if self._cancel.is_set():
            raise Cancelled("stopped by the user")
        if q.answer is None:
            self.on_event("question_timeout", {"task": task, "question": q.public()})
            return (f"(no answer from the user within {self.cfg.lim('ask_timeout') // 60} minutes: continue with "
                    f"your best judgement, or finish and say what you need)")
        self.on_event("answered", {"task": task, "question": q.public(),
                                   "answer": "(hidden)" if q.secret else "(answered)" if kind == "location" else q.answer})
        return q.answer

    def set_project(self, path: str | None) -> str | None:
        """Open a project folder for personas with the `project` tool (None closes it)."""
        if path:
            p = Path(path).expanduser().resolve()
            if not p.is_dir():
                raise NotADirectoryError(str(p))
            self.project = str(p)
        else:
            self.project = None
        return self.project

    def flag(self, note: str = "", turn: int | None = None) -> dict[str, Any] | None:
        """The user says a turn's answer was wrong (dashboard thumbs-down, CLI /bad): log it as a failure,
        with the lead task's work log from its checkpoint, so the refinement loop can work on it. Confident
        wrong answers are the failures no detector logs (live: a regex test summary that miscounted its own
        cases, a handed-over CSV that held only its file name). -> the failure row, or None (no such turn)."""
        t = turn or self.turn_no
        seen = self.turns_seen.get(t)
        if seen is None:
            return None
        from .failures import from_workdir
        task = {}
        if seen["workdir"] and (Path(seen["workdir"]) / "checkpoint.json").is_file():
            try:
                task = from_workdir(Path(seen["workdir"]))
            except (OSError, ValueError):
                task = {}
        note = str(note or "").strip()
        files = ", ".join(Path(a).name for a in seen["artifacts"])
        row = self.failures.record(
            source="user", kind="user_flagged", summary=(note or "the user marked this answer as wrong")[:500],
            session=self.session, turn=t, task=seen["task"], persona=seen["persona"], model=seen["model"],
            request=seen["request"], answer=seen["answer"], work_log=task.get("work_log", ""), workdir=seen["workdir"],
            detail=(f"The user's note: {note}\n" if note else "") + (f"Files handed over: {files}" if files else ""))
        self.on_event("failure", {"failure": {k: row[k] for k in ("id", "source", "kind", "summary", "persona", "task")}})
        return row

    def _background(self, kind: str, fn, task: Task) -> None:
        """Run fn after the task, on its own thread, metered as `kind` for that task (spot checks); joined
        by wait_learning() like learning is."""
        turn_no = getattr(self._tl, "turn", self.turn_no)

        def run() -> None:
            self._tl.turn, self._tl.persona, self._tl.task, self._tl.kind = turn_no, task.to, task.id, kind
            fn()
        if self.learn_sync:
            run()
            return
        t = threading.Thread(target=run, name=kind, daemon=False)
        self._track(t)

    def _audit_llm(self, persona: str, own):
        """The model a spot check uses: config failures.audit_model "same" (the task's own: no model swap)
        or "strong" (the persona's strong-tier model, for tasks the fast tier did)."""
        mode = str((self.cfg.raw.get("failures") or {}).get("audit_model") or "same")
        if mode == "strong" and persona in self.personas:
            return self._llm(self.personas[persona], "strong")
        return own

    def _track(self, t: threading.Thread) -> None:
        """Start a background thread wait_learning() joins. (Under a lock: two threads replacing the list at once
        each dropped the other's thread, which wait_learning() then never waited for.)"""
        with self._threads_lock:
            self._learn_threads = [x for x in self._learn_threads if x.is_alive()] + [t]
        t.start()

    def wait_learning(self, timeout: float | None = None) -> None:
        with self._threads_lock:
            threads = list(self._learn_threads)
        for t in threads:
            t.join(timeout)

    def _learn(self, persona: str, message: str, result: WorkerResult, learn: bool = True,
               check_fit: bool = False) -> None:
        """After a turn, off the critical path: learn (facts, skills), then let the forge see what
        was learned (a skill no persona wants) and the request itself (when `check_fit` and Jev says no
        persona, a created one included, is for it)."""
        if result.llm is None:
            return
        used = [self.roster[n] for n in result.skills if n in self.roster]

        self.learner.cancel = threading.Event()  # a fresh flag for this learning run
        turn_no = self.turn_no

        def run() -> None:
            self._tl.turn, self._tl.persona, self._tl.task, self._tl.kind = turn_no, persona, None, "learn"
            out = None
            if learn:
                out = self.learner.after_turn(persona, message, result.answer, result.transcript, result.steps,
                                              used, result.llm, self.session,
                                              result.worth_a_skill if lightmod.worker_learns(self.jev.light) else None)
                if out.skill:  # a new or improved skill is picked up from the next turn on
                    self.roster = load_roster(self.cfg.skills_dirs, self.lesson_dirs)
            made = False
            try:
                if out and out.skill and out.skill_action == "created":
                    skill = parse_skill(Path(out.skill))
                    if skill and self.tiers.enabled and self.tiers.started():   # it gets a home like every other skill
                        made = bool(self.forge.assign_skill(skill, result.llm).created)
                        self.roster = load_roster(self.cfg.skills_dirs, self.lesson_dirs)
                    else:
                        made = bool(skill and self.forge.note_skill(skill, result.llm))
                if check_fit and self._unfit(message) and self.forge.note_no_fit(
                        message, result.llm, f"{self.session}/{persona}"):
                    made = True
            except Cancelled:
                self.on_event("learn_error", {"error": "persona creation skipped: a new turn started"})
            except Exception as e:  # noqa: BLE001 - best effort; never break a turn
                self.on_event("learn_error", {"error": f"persona creation: {type(e).__name__}: {e}"})
            if made:
                self.reload_personas()

        if self.learn_sync:
            run()
            return
        t = threading.Thread(target=run, name="learn", daemon=False)
        self._track(t)

    def _unfit(self, message: str) -> bool:
        """Jev says no assistant (a created persona included) is for this request."""
        fit = self.jev.no_fit(message, self.personas)
        return fit is not None and fit >= self.cfg.t("no_fit")

    def forge_sweep(self) -> list:
        """Look at every learned skill that has no owner for one no persona wants (CLI /forge, dashboard)."""
        persona = self.personas.get(self.cfg.default_persona) or next(iter(self.personas.values()))
        self.learner.cancel = threading.Event()
        self._tl.turn, self._tl.persona, self._tl.task, self._tl.kind = self.turn_no, persona.name, None, "learn"
        try:
            return self.forge.sweep(self.roster, self._llm(persona))
        finally:
            self.reload_personas()

    def assign_skills(self, fresh: bool = False, create: bool = True, dry_run: bool = False) -> list:
        """Jev gives every skill not yet looked at its home, and a new persona is drafted for one that fits none (CLI
        /assign, `paragon assign`). `fresh`: look at all of them again. The first run also dates the personas from memory."""
        persona = self.personas.get(self.cfg.default_persona) or next(iter(self.personas.values()))
        self.learner.cancel = threading.Event()
        self._tl.turn, self._tl.persona, self._tl.task, self._tl.kind = self.turn_no, persona.name, None, "learn"
        if not dry_run and not self.tiers.started():
            self.tiers.seed("persona", self.memory.last_turns())
        try:
            return self.forge.assign_all(self.roster, None if dry_run else self._llm(persona), fresh, create, dry_run)
        finally:
            self.reload_personas()

    def _persona_shelves(self, *also: str) -> tuple[dict[str, Persona], dict[str, Persona]]:
        """(first tier, second tier) of personas; a broken tiers.db must not cost a turn: then every persona is read."""
        try:
            return self.tiers.persona_shelves(self.personas, (self.cfg.default_persona, self.current or "", *also))
        except Exception as e:  # noqa: BLE001
            self.on_event("tiers_error", {"error": f"{type(e).__name__}: {e}"[:300]})
            return self.personas, {}

    def _skill_shelves(self, persona: Persona, roster: dict) -> tuple[list[str], list[str]] | None:
        try:
            return self.tiers.skill_shelves(persona, roster)
        except Exception as e:  # noqa: BLE001
            self.on_event("tiers_error", {"error": f"{type(e).__name__}: {e}"[:300]})
            return None

    def _note_use(self, persona: Persona, skills: SkillDecision) -> None:
        """What this task used moves to the first tier; a skill it found in its second tier is its own from now on."""
        try:
            self.tiers.touch("persona", persona.name)
            for name in skills.skills:
                self.tiers.touch("skill", name)
                if skills.tier == 2:
                    self.tiers.add_home(name, persona.name)
        except Exception as e:  # noqa: BLE001 - bookkeeping must never cost a task
            self.on_event("tiers_error", {"error": f"{type(e).__name__}: {e}"[:300]})

    def _skill_index(self, task: Task, persona: Persona, roster: dict, shelves) -> list:
        """No Jev: the skills listed in the worker's prompt for it to choose from - the ones Jev would have read (the first
        tier and the second-tier ones sharing a word with the request), at most limits.tier_seats. A chat persona has no
        REPL to read one with: none."""
        if not persona.code:
            return []
        n = self.cfg.lim("tier_seats")
        if shelves is None:
            offered = {s.name: s.description for s in roster.values() if persona.offered_skill(s)}
            names = seats(task.jev_text, offered, {}, n)
        else:
            first, second = shelves
            names = seats(task.jev_text, {k: roster[k].description for k in first if k in roster},
                          {k: roster[k].description for k in second if k in roster}, n)
        return [roster[k] for k in names if k in roster]

    def reload_personas(self) -> None:
        """Pick up personas the forge created, approved or deleted (the hand-written ones are untouched,
        so changes made to them in memory stay), and the ownership it gave learned skills."""
        fresh = load_personas(self.cfg.personas_dirs)
        learned = {p.name for p in load_learned(self.cfg.personas_dirs)}
        # one assignment, so a turn starting meanwhile never finds a persona missing
        self.personas = {n: (p if n in learned else self.personas.get(n, p)) for n, p in fresh.items()}
        self.roster = load_roster(self.cfg.skills_dirs, self.lesson_dirs)

    def close(self) -> None:
        """Let go of this harness: its MCP servers, stopped if this harness started them (the hub's devices,
        browser dock and accounts belong to the hub and stay). Safe twice; never raises - a harness that will
        be dropped has nothing left to fail at."""
        mcp, self.mcp = getattr(self, "mcp", None), None   # (None stays None: close() before the hub is built)
        if mcp is not None:
            try:
                mcp.close()
            except Exception:  # noqa: BLE001
                pass

    # -- tasks -----------------------------------------------------------------------
    def run_task(self, task: Task, goal: str, allow_collab: bool, resume: dict | None = None,
                 model: dict | None = None) -> WorkerResult:
        persona = self.personas[task.to]
        swteim = goalmod.settings(self.cfg.raw) if task.parent is None and self._swteim else None
        if swteim:   # /goal: the lead worker gets the long-task step limit (its hand-offs keep their own)
            persona = replace(persona, max_steps=int(swteim["max_steps"]))
        else:        # the Settings page's step limit (a Blueprint team's own, else every assistant's), over the persona's
            cap = self.step_limit or (self.cfg.limits or {}).get("max_steps")
            if cap:
                persona = replace(persona, max_steps=int(cap))
        if "devices" in persona.tools and not self.devices_online():
            # no other computer is connected: the tool, its guide and its pointer would be noise in every prompt
            persona = replace(persona, tools=[t for t in persona.tools if t != "devices"])
        turn_no = getattr(self._tl, "turn", self.turn_no)
        self._tl.turn, self._tl.persona, self._tl.task, self._tl.kind = turn_no, persona.name, task.id, "llm"
        # one roster for the whole task: learning (another thread) swaps self.roster for a fresh one when it writes a
        # skill, and a skill picked from the old roster but deleted meanwhile raised a KeyError that ended the turn
        roster = self.roster
        shelves = self._skill_shelves(persona, roster)
        no_jev = lightmod.no_jev(self.jev.light)
        index: list = []   # no Jev: the skills the worker may read, listed in its prompt (it picks one itself)
        if no_jev:
            skills, index = SkillDecision([]), self._skill_index(task, persona, roster, shelves)
        else:
            skills = self._safe("skills", lambda: self.jev.pick_skills(task.jev_text, persona, roster, shelves),
                                SkillDecision([]))
        self.on_event("skills", {"task": task, "decision": skills})
        self._note_use(persona, skills)
        candidates = self.memory.candidates(persona.name, self.cfg.lim("memory_candidates_own"),
                                            self.cfg.lim("memory_candidates_shared"), task.jev_text,
                                            self.cfg.lim("memory_search"),
                                            self.cfg.lim("memory_facts"))
        if task.history:  # those turns are already in the conversation itself
            said = [f"User: {h[0]}\n" for h in task.history]
            candidates = [c for c in candidates if not any(s in c for s in said)]
        if no_jev:   # the snippets sharing the most words with the request; recall() finds the rest
            near = shortlist(task.jev_text, {str(i): c for i, c in enumerate(candidates)}, self.cfg.lim("max_memory_chunks"))
            mem = MemoryDecision([candidates[int(i)] for i in near], [])
        else:
            mem = self._safe("memory", lambda: self.jev.gate_context(task.jev_text, candidates),
                             MemoryDecision([], []))
        self.on_event("memory", {"task": task, "decision": mem, "candidates": len(candidates)})
        collab = CollabDecision([], {})
        if allow_collab and persona.code and self.cfg.lim("collab_suggest") and not no_jev:
            collab = self._safe("collab", lambda: self.jev.collab(task.jev_text, persona, self._persona_shelves(persona.name)[0]), collab)
            self.on_event("collab", {"task": task, "decision": collab})
        requestable = {n: p.description for n, p in self.personas.items()
                       if persona.may_request(n) or n in collab.suggested}
        tools = self._pick_tools(task, persona)
        if self.origin_device() and "devices" in persona.tools and "devices" not in tools.tools:
            # written on another computer: "my Downloads", "open Notepad" happen there, so the worker needs the guide
            # whatever the words (Jev judges the request alone and would pick the desktop or project tool for them)
            tools.tools.append("devices")
        self.on_event("tools", {"task": task, "decision": tools})
        catalog = self.mcp.catalog() if tools.mcp else {}
        picked = [roster[s] for s in skills.skills if s in roster]
        notes = {"nango": self._nango_summary(loud=True)} if "nango" in tools.tools else {}
        if "devices" in persona.tools:   # (said with the guide or, when Jev did not pick it, with its pointer line)
            notes["devices"] = self._devices_note()
        where = self._where_note("devices" in persona.tools)
        servers = self._mcp_servers_for(persona)
        system = build_system(persona, picked, requestable, collab.suggested, tools.tools,
                              [catalog[k] for k in tools.mcp if k in catalog], tool_notes=notes, where=where,
                              skill_index=index, mcp_servers=servers)
        # what the worker is told to do: the enhanced text when the enhancer rewrote the request (jevh/enhance.py);
        # task.text and task.current stay the user's own words for the gate, compaction and progress checks
        request = task.enhanced or task.text
        ctx = {"request": request, "memory": mem.kept, "inputs": task.inputs,
               "skills": {s.name: s.body for s in [*picked, *index]}, "folders": self._folders()}
        env = dict(self.tool_env)   # (the REPL gets these; the process environment is left alone)
        # tools_jev: local is the shipped default, not a choice: with no Jev there is no adapter to ask anyway
        if no_jev and "JEVH_TOOLS_JEV" not in os.environ and str(self.cfg.tools.get("tools_jev", "")).strip().lower() != "cloud":
            env["JEVH_TOOLS_JEV"] = "worker"   # the REPL tools' picks go to the task's model (tools/_pick.py HostJev)
        if self.training is not None:
            env[training.ENV_TURN] = str(self._where()["turn"])
        if "browser" in persona.tools:
            env["JEVH_BROWSER_HEADED"] = "1" if self.watch_browser else "0"
            # bot checks stop it on every site only when config tools.browser_bot_check is on; off (the default) stops it
            # nowhere. Always set, and anything but an explicit on leaves the stop off
            check = self.cfg.tools.get("browser_bot_check", False)
            env["JEVH_BROWSER_BOT_CHECK"] = "1" if check is True or str(check).strip().lower() in (
                "1", "true", "on", "yes") else "0"
            # the sites the request names: goto() points out a mistyped one (live: "blavedemo.com")
            env["JEVH_TASK_HOSTS"] = " ".join(dict.fromkeys(
                re.findall(r"(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?=[/:\s)\"',]|$)", request.lower())))[:2000]
            if self.browser_dock:   # (even with Watch browser off: browser_mode() asks for a visible browser to sign in on)
                env["JEVH_BROWSER_DOCK"] = str(self.session_dir / "browsers")
                env["JEVH_BROWSER_KEEP"] = "1"   # its Chrome stays open between turns; the dashboard closes it with the session
                try:   # a turn of this session asked for a browser to sign in on (nango.browser_mode()): so do the next ones
                    mode = json.loads((self.session_dir / "browser-mode.json").read_text(encoding="utf-8"))
                    env["JEVH_BROWSER_HEADED"] = "1"
                    if mode.get("profile"):
                        env["JEVH_BROWSER_PROFILE"] = str(mode["profile"])
                except (OSError, ValueError, AttributeError):
                    pass
        if self.project and "project" in persona.tools:
            ctx["project"] = self.project
            env["JEVH_PROJECT"] = self.project
            env["JEVH_RULE_BLOCK"] = str(self.cfg.t("rule_block"))
        tier = self._pick_tier(task, persona, model)
        self.on_event("tier", {"task": task, "decision": tier})
        llm = self._llm(persona, tier.tier, model)
        if getattr(llm, "native_tools", False):   # acting is a `python` tool call, not a fenced block
            system = build_system(persona, picked, requestable, collab.suggested, tools.tools,
                                  [catalog[k] for k in tools.mcp if k in catalog], native=True, tool_notes=notes,
                                  where=where, skill_index=index, mcp_servers=servers)
        handles = Handles(self._start_request, task, goal, requestable)
        handlers = {
            "llm_query": lambda prompt, data=None: llm.chat([{"role": "user", "content": (
                prompt if data is None else f"{prompt}\n\n---\n{data}")}]).text,
            "jev": lambda state, questions: self.jev._ask("worker_jev", state, questions).as_dict(),
            # browser.look(): the worker's own model looks at a screenshot (canvas games, charts, boards)
            "look": lambda path, question: see_image(llm, path, question),
            "request": lambda to, text, inputs=None: handles.wait(handles.start(to, text, inputs)),
            "request_async": lambda to, text, inputs=None: handles.start(to, text, inputs),
            "wait": lambda h, timeout=None: handles.wait(h, timeout),
            "mcp": lambda key, arguments: self._mcp_call(persona, key, arguments),
            "mcp_find": lambda query, server=None, n=8: self._mcp_find(persona, query, server, n),
            "recall": lambda query, k=5: self._recall(query, k),
            "remember": lambda fact: self.learner.remember(str(fact), f"{self.session}/{persona.name}"),
            "ask_user": lambda question, options=None, secret=False: self._ask_user(task, persona, question,
                                                                                    options, secret),
            "ask_location": lambda why="": self._ask_location(task, persona, why),
            "say": lambda text, files=None: self._say(task, persona, text, files),
            "report_failure": lambda what, detail="": self.failure_watch.report(task, what, detail),
        }
        seat = self.team if task.parent is None else None
        handlers["team_say"] = lambda text, files=None: seat.post(text, files) if seat is not None else \
            "(nobody else is at work with you: nothing was posted)"
        workdir = Path(resume["workdir"]) if resume and resume.get("workdir") else \
            self.session_dir / f"u{turn_no}t{task.id}-{persona.name}"   # task ids restart every turn
        if "devices" in persona.tools:
            handlers["device"] = lambda ref, op, args=None, kwargs=None: self._device_call(
                task, handlers, workdir, ref, op, args, kwargs)
        task.checkpoint = workdir / "checkpoint.json"
        worker = Worker(persona, llm, workdir, self.artifacts,
                        handlers, {t: f"jevh.tools.{t}" for t in persona.tools},
                        self.cfg.lim("repl_timeout"), self.cfg.lim("output_cap"),
                        lambda kind, data: self._on_worker(kind, data, task), env,
                        self._cancel, self._verify_fn(task, persona) if persona.code and self.verifier.enabled else None,
                        int(self.verifier.settings.get("max_bounces", 2)),
                        self._progress_fn(task), self.cfg.t("stall"), self.cfg.lim("progress_every"),
                        self.cfg.lim("compact_tokens"), self.cfg.lim("keep_steps"), task.checkpoint)
        worker.keep_reasoning = self.cfg.lim("keep_reasoning")
        worker.deadline = self.deadline                 # (a Blueprint worker's share of the team's time; None: no clock)
        worker.quiet_timeout = self.cfg.lim("team_quiet_timeout") or None
        worker.team = seat
        worker.narrate = bool(self.cfg.lim("narrate"))
        worker.budget = self._budget_fn(worker)
        cs = self.context_settings   # (jevh/context.py) how the prompt is sized and what compaction keeps
        worker.measure, worker.archive = bool(cs.get("measure")), bool(cs.get("archive"))
        worker.log_share, worker.note_tail = float(cs.get("log_share") or 0), bool(cs.get("note_tail"))
        worker.retry_delay = float(interject.settings(self.cfg.raw)["retry_delay"])
        worker.task_id, worker.parent_id = task.id, (task.parent.id if task.parent else None)
        if swteim:
            worker.method = goalmod.method(int(swteim["max_steps"]), bool(swteim["clarify"]), str(swteim["method"]))
            if swteim["remind"]:   # the order the method asks for, checked by the harness (GOAL.md, then the deliverable)
                worker.goal_watch = goalmod.Watch(workdir, task.text, int(swteim["goal_by"]), int(swteim["deliver_by"]))
        if task.parent is None and not resume and task.history:   # a follow-up: start where the last turn left off
            worker.carry_from = self._previous_folder(turn_no, persona.name)
            if worker.carry_from is not None and self.cfg.lim("session_context"):
                worker.continue_from = self._read_checkpoint(worker.carry_from / "checkpoint.json")
        worker.step_value, worker.keep_at = self._compact_fn(task), self.cfg.t("compact_keep")
        if self.cfg.lim("thinking_watch"):
            worker.thinking_watch = self._watch_fn(task)
            worker.watch_every, worker.watch_after = self.cfg.lim("watch_every"), self.cfg.lim("watch_after")
        if tier.tier == "fast" and self.tier_mode != "fast":   # quality first: a bounced fast answer escalates
            worker.escalate = lambda: self._llm(persona, "strong")
        task.started = time.time()
        self.on_event("start", {"task": task, "model": getattr(llm, "name", "?")})
        self._workers.add(worker)
        if task.parent is None:   # the user's messages while the turn runs go to the lead worker (interject.py)
            with self._ilock:
                self._lead, self._lead_task, self._phase = worker, task, "working"
                early, self._early = self._early, []
            for text, replaces in early:   # sent while the harness was still choosing the skills and tools
                worker.steer(text, abort=False, replaces=replaces)
        try:
            if self._cancel.is_set():
                raise Cancelled("stopped by the user")
            result = worker.run(request, ctx, system, task.history, resume)
            result.skills, result.llm = list(skills.skills), worker.llm   # the loaded one, if it escalated
            if task.parent is None:   # its follow-ups start on the strong model: no swap back and forth
                self._escalated = worker.escalated
            task.status = "done"
        except Cancelled:
            result = WorkerResult(answer=STOPPED_NOTE, stopped="cancelled")
            task.status = "cancelled"
        except Exception as e:  # noqa: BLE001 - a dead model server must not kill the harness
            if self._cancel.is_set():  # the stop killed the REPL under it mid-call: that's the stop, not a failure
                result = WorkerResult(answer=STOPPED_NOTE, stopped="cancelled")
                task.status = "cancelled"
            else:
                result = WorkerResult(answer=f"[{persona.name} failed: {type(e).__name__}: {e}]",
                                      stopped="error")
                task.status = "failed"
        finally:
            self._workers.discard(worker)
            left = worker.take_unapplied()   # messages that came too late for it to use: the next request
            if left and not self._cancel.is_set():
                with self._ilock:
                    self._queue[0:0] = left
                self.on_event("queued", {"texts": left, "late": True, "queue": self.queued()})
            if task.parent is None:
                with self._ilock:
                    if self._lead is worker:
                        self._phase = "finishing"
        # hand-offs the worker started but never waited for: finish them and keep their files
        for res in handles.collect_unwaited():
            result.artifacts = list(result.artifacts) + [a for a in res["artifacts"] if a not in result.artifacts]
            self.on_event("unwaited", {"task": task, "result": res})
        task.answer, task.artifacts = result.answer, result.artifacts
        task.finished = time.time()
        self.on_event("done", {"task": task, "result": result})
        return result

    def _start_request(self, parent: Task, to: str, text: str, inputs: list[str], goal: str,
                       requestable: dict[str, str]) -> Future:
        """Checks + Jev approval run in the caller's thread (fast); the approved sub-task runs
        on its own thread. Always returns a Future of {status, answer, artifacts}."""
        requester = self.personas[parent.to]

        def rejected(reason: str) -> Future:
            t = self.board.reject(parent, requester.name, to, text, reason)
            self.on_event("request", {"task": t, "approved": False, "reason": reason})
            f: Future = Future()
            f.set_result({"status": "rejected", "answer": reason, "artifacts": []})
            return f

        if self._cancel.is_set():
            return rejected("the user stopped this turn")
        if to not in self.personas:
            return rejected(f"unknown assistant '{to}'. Available: {', '.join(requestable)}")
        if to not in requestable:
            return rejected(f"{requester.name} may not call {to}. Available: {', '.join(requestable)}")
        try:
            self.board.check(parent, to)  # fail fast before spending a Jev call
        except LimitError as e:
            return rejected(str(e))
        approval = self._safe("approve", lambda: self.jev.approve_request(
            requester, self.personas[to], text, goal), None)
        if approval is not None and not approval.approved:
            return rejected(f"Jev declined: {approval.reason}")
        try:
            sub = self.board.open_checked(parent, requester.name, to, text, inputs)
        except LimitError as e:  # a parallel sibling took the last slot meanwhile
            return rejected(str(e))
        self.on_event("request", {"task": sub, "approved": True,
                                  "scores": approval.scores if approval else {}})
        fut: Future = Future()

        def run() -> None:
            try:
                res = self.run_task(sub, goal, allow_collab=False)
                fut.set_result({"status": sub.status, "answer": res.answer, "artifacts": res.artifacts})
            except BaseException as e:  # noqa: BLE001 - never leave a waiter hanging
                sub.status = "failed"
                fut.set_result({"status": "failed", "answer": f"{type(e).__name__}: {e}", "artifacts": []})

        threading.Thread(target=run, name=f"task-{sub.id}-{to}", daemon=True).start()
        return fut

    # -- helpers ---------------------------------------------------------------------
    def _open_training(self) -> training.TrainingLog | None:
        """Training data (jevh/training.py), when config `training` asks for it. It never gets in a turn's way."""
        s = training.settings(self.cfg.raw)
        if not s["enabled"]:
            return None
        try:
            log = training.TrainingLog(self.cfg.workspace / "training.db", s)
        except Exception as e:  # noqa: BLE001
            print(f"training data: {type(e).__name__}: {e}", file=sys.stderr)
            return None

        def note(step: str, where: str, state: Any, questions: dict, resp: Any) -> None:
            w = self._where()
            try:
                log.decision(step, where, state, questions, resp, self.session, w["turn"], w["persona"])
            except Exception as e:  # noqa: BLE001
                print(f"training data: {type(e).__name__}: {e}", file=sys.stderr)
        self.jev.on_decision = note
        return log

    def _where(self) -> dict[str, Any]:
        return {"turn": getattr(self._tl, "turn", self.turn_no), "persona": getattr(self._tl, "persona", ""),
                "task": getattr(self._tl, "task", None), "kind": getattr(self._tl, "kind", "llm")}

    def _record(self, **kw) -> None:
        w = self._where()
        kw.setdefault("persona", w["persona"])
        kw.setdefault("task", w["task"])
        try:
            self.usage.record(session=self.session, turn=w["turn"], **kw)
        except Exception:  # noqa: BLE001 - accounting must never break a turn
            pass

    def _on_worker(self, kind: str, data: dict, task: Task) -> None:
        if kind == "steer":   # the task is now what the user last asked for: the gate, the progress check and
            task.said.append((data["text"], bool(data.get("replaces"))))   # compaction all judge Task.current
            self._said.append(data["text"])
        if kind == "tool_usage":
            self._record(kind="jev_tools", model=str(self.cfg.jev.get("backend", "")), calls=data.get("calls", 0),
                         input_tokens=data.get("tokens", 0), seconds=data.get("seconds", 0.0))
            return
        if kind == "narrate":   # shown in the chat like say(); the memory keeps only the last few (_said_notes)
            self._narrated.append(data["text"])
            self.on_event("say", {"task": task, "persona": data.get("persona", task.to), "text": data["text"],
                                  "narration": True})
            if data.get("update"):   # (the worker's answer to an update, with no code beside it)
                self._update_heard()
            return
        self.on_event(kind, {**data, "task_id": task.id})

    def _pick_tools(self, task: Task, persona: Persona) -> ToolDecision:
        """Which tool guides (and MCP tools) this task's prompt carries."""
        if not persona.code:
            return ToolDecision([])
        own = {t: TOOLS[t].description for t in persona.tools
               if t in TOOLS and (t != "project" or self.project)}
        if "devices" in own:   # Jev judges "on my laptop" knowing which computers are there
            own["devices"] = own["devices"].replace("{connected}", ", ".join(self.devices_online()))
        if "nango" in own and (accounts := self._nango_summary()):   # Jev judges "my email" knowing Gmail is connected
            own["nango"] += f" ({accounts.rstrip('.')})"
        mcp = {}
        if persona.mcp and self.mcp:
            mcp = {k: t.description for k, t in self.mcp.catalog().items() if persona.allows_mcp(k)}
        if not own and not mcp:
            return ToolDecision([])
        fallback = ToolDecision(list(own))  # Jev down: all guides (capability beats a lean prompt)
        if lightmod.no_jev(self.jev.light):   # every guide, and the MCP tools of a server the request names, by words
            named = [srv for srv in dict.fromkeys(k.partition(".")[0] for k in mcp)
                     if re.search(rf"\b{re.escape(srv)}\b", task.jev_text, re.I)]
            near = shortlist(task.jev_text, {k: f"{k} {d}" for k, d in mcp.items() if k.partition(".")[0] in named},
                             self.cfg.lim("max_mcp_tools"))
            return ToolDecision(list(own), mcp=near)
        servers = self.mcp.about() if mcp else None
        return self._safe("tools", lambda: self.jev.pick_tools(task.jev_text, own, mcp, servers), fallback)

    def devices_online(self) -> list[str]:
        hub = self.devices
        return hub.online() if hub is not None else []

    def origin_device(self) -> str | None:
        """The connected device this turn's message was written on, or None (the hub, a phone, unknown)."""
        o = self.origin
        if not o or o == "here":
            return None
        return next((n for n in self.devices_online() if n.lower() == str(o).lower()), None)

    def _where_note(self, can_reach: bool = True) -> str | None:
        """For the Environment section, when the user writes from another computer: that their things are there, and
        that this REPL is not. (Live, 2026-10-12: told only in the devices guide, a worker asked for "note.txt in my home
        folder" from a device opened ~/... on the hub with plain Python.) `can_reach`: the persona has the devices tool.
        Without it, or from a computer that is not connected (a phone), the worker is still told it is not in front of
        the user: live 2026-10-12, asked "did you open that on bilbo or the hub? because im on bilbo", a worker without
        the tool answered "Which one is DESKTOP-AUIDSM2?"."""
        o = self.origin_device()
        hub_name = getattr(self.devices, "here", "") or "the hub"
        if not o:
            if self.origin != ELSEWHERE:
                return None
            return (f"The user is writing from another device (a phone, or a computer not connected to this one), not on "
                    f"this computer ({hub_name}): they don't see its screen. A page, window or file you open here shows "
                    f"on {hub_name}, not in front of them - say so, and give them a link or the file instead.")
        if not can_reach:
            return (f"The user is writing from {o}, another of their computers - not on this computer ({hub_name}), and "
                    f"you have no tool that acts on {o}. What you open, run or change happens on {hub_name}, where they "
                    f"can't see it: say so plainly, and give them a link or the file instead.")
        return (f"The user is writing from {o}, another of their computers - not the one this REPL runs on. Their files, "
                f"folders, apps and screen (\"my home folder\", \"my Downloads\", \"this computer\") are on {o}: reach them "
                f"with devices.get({o!r}). Python's open() and os here, and the project, desktop and browser tools, see "
                f"the hub ({hub_name}), not {o}; use the hub only when the user names it.")

    def _devices_note(self) -> str:
        """The line the worker's prompt carries while a device is online: which computers there are, and which one "this
        computer" is - the one the user is writing on (Hub.start_turn's origin), when that is known."""
        names = ", ".join(self.devices_online())
        hub_name = getattr(self.devices, "here", "") or "the hub"
        if not names:   # (it said "Connected now: ." with none online)
            return f"No other computer is connected right now: everything you do happens on this one ({hub_name})."
        tools_here = "browser, desktop, project and start_job act on the hub"
        o = self.origin_device()
        if o:
            return (f"Connected now: {names}. The user is writing from {o}: their files and folders, apps, screen and "
                    f"\"this computer\" are {o}'s, so do it there with devices.get({o!r}) - unless they name another "
                    f"computer. {tools_here} ({hub_name}) only.")
        if self.origin == "here":
            return (f"Connected now: {names}. The user is writing on the hub itself ({hub_name}): \"this computer\" is the "
                    f"hub, where browser, desktop, project and start_job act; another computer only when they name it, "
                    f"through devices.get(name).")
        return (f"Connected now: {names}. Anything the user wants done ON one of them goes through devices.get(name): "
                f"{tools_here} (this computer) only.")

    def _device_call(self, task: Task, handlers: dict, workdir: Path, ref, op: str, args=None, kwargs=None):
        """A worker's `devices` call (jevh/tools/devices.py): made on the device through the dashboard's DeviceHub, with
        this turn's Stop. Files the device sends back land in the task's folder, from-devices/<device>/. While it runs,
        the device's tools may ask back: its browser's or desktop's look() (the worker's own model) and a question to the
        user (the desktop tool asking whether it may type a password), shown with the device's name."""
        from .devices import wire
        hub = self.devices
        if hub is None:
            raise RuntimeError("no devices here: the user's other computers connect to the dashboard (paragon dashboard / "
                               "paragon app), not to the command line")
        if op == "list":
            return hub.list() + [{"name": hub.here or "this computer", "here": True, "online": True,
                                  "note": "the hub itself: use the ordinary tools for it"}]
        kwargs = dict(kwargs or {})
        timeout = float(kwargs.pop("_timeout", 600))
        incoming = workdir / "from-devices"

        def on_host(name: str, *a, **k):
            a = wire.unpack_files(list(a), incoming / "_asked")
            if name == "ask_user" and a:
                a[0] = f"[on {ref}] {a[0]}"
            return handlers[name](*a, **k)
        started = time.time()
        error = None
        try:
            value = hub.call(str(ref), str(op), list(args or []), kwargs, timeout=timeout, cancel=self._cancel,
                             on_host=on_host)
        except Exception as e:
            error = str(e)
            raise
        finally:
            self.on_event("device_call", {"task": task, "device": str(ref), "op": str(op),
                                          "seconds": round(time.time() - started, 1), "error": error})
        return wire.unpack_files(value, incoming / wire.safe_name(str(ref)))

    def _progress_fn(self, task: Task):
        def circles(log: str) -> float:
            r = self.jev._ask("progress", {"request": task.current[:1500], "work_log": log[-4000:]},
                              {"circles": noul(CIRCLES_Q)})
            return r["circles"].noul
        return circles

    def _budget_fn(self, worker: Worker):
        """-> () -> where this worker's compaction starts, from the context window of the model it uses *now* (it may
        have been swapped for the strong one) - or None when that model's window is not known: compact_tokens stands
        (jevh/context.py). A worker on a made-up model (tests) has no window to ask for."""
        settings, fallback = self.context_settings, self.cfg.lim("compact_tokens")

        def budget():
            ask = getattr(worker.llm, "window", None)
            window = ask() if callable(ask) else None
            if window is None:
                return None
            return ctxwin.budget(window, getattr(worker.llm, "max_tokens", None), fallback, settings)
        return budget

    def _compact_fn(self, task: Task):
        """-> (old step texts, where the work is now) -> P(the rest of the task needs each step).
        One call per step: batching the steps into one call scored them lower (10/18 needed kept at
        0.8 vs 16/18) and was no faster (~0.2 s a step either way)."""
        def value(steps: list[str], now: str) -> list[float]:
            state = {"task": task.current[:1500], "now": now[-2000:]}
            return [self.jev._ask("compact", {**state, "step": s[:4500]}, {"info": noul(COMPACT_Q)})["info"].noul
                    for s in steps]
        return value

    def _watch_fn(self, task: Task):
        """-> (reasoning so far) -> why to pause it ("testable" / "searching") or None. Jev on the end
        of a long think: hand-work code does exactly (TESTABLE_Q), or theory after theory (STUCK_Q
        well above CHECKING_Q)."""
        def watch(thinking: str) -> str | None:
            r = self.jev._ask("thinking_watch", {"task": task.current[:1500], "thinking": thinking[-2500:]},
                              {"testable": noul(TESTABLE_Q), "stuck": noul(STUCK_Q), "checking": noul(CHECKING_Q)})
            p, search = r["testable"].noul, r["stuck"].noul - r["checking"].noul
            self.on_event("thinking_watch", {"task": task, "p": round(p, 3), "search": round(search, 3),
                                             "chars": len(thinking)})
            if p >= self.cfg.t("testable"):
                return "testable"
            return "searching" if search > self.cfg.t("searching") else None
        return watch

    def _verify_fn(self, task: Task, persona: Persona):
        project = self.project
        # the worker's REPL runs in its workdir, where project.py keeps the originals of files it touches
        backups = task.checkpoint.parent / ".project_backups" if task.checkpoint else None

        def review(prompt: str, tier: str) -> str:   # a risky change's full review (tier: the gate's pick)
            self.on_event("review", {"task": task, "persona": persona.name, "tier": tier})
            return self._llm(persona, tier).chat([{"role": "user", "content": prompt}], cancel=self._cancel).text

        def check(answer: str, artifacts: list[str], transcript: list[dict], changed: list[str],
                  task_idx: int | None = None):
            # the user changed the request while it ran and named a file: that file, not an earlier one, is due
            last = task.said[-1][0] if task.said else ""
            return self.verifier.check(task.current, answer, artifacts, work_log(transcript, answer=answer),
                                       project, changed, evidence=seen_text(transcript, task_idx),
                                       backups=backups, review=review,
                                       files_from=last if DELIVERABLE.search(last) else None)
        return check

    def _mcp_servers_for(self, persona: Persona) -> list[str]:
        """The MCP servers this persona may call tools of (mcp_find() lists their tools)."""
        if not (persona.code and persona.mcp and self.mcp):
            return []
        keys = [k for k in self.mcp.catalog() if persona.allows_mcp(k)]   # (started already: _pick_tools read it)
        return list(dict.fromkeys(k.partition(".")[0] for k in keys))

    def _mcp_find(self, persona: Persona, query: str, server: str | None = None, n: int = 8) -> list[str]:
        """mcp_find() in the REPL: the MCP tools this persona may call that share the most words with `query`, as
        signatures with their descriptions (one server's only, when `server` is given)."""
        cat = {k: t for k, t in self.mcp.catalog().items() if persona.allows_mcp(k)
               and (not server or k.partition(".")[0] == server)}
        near = shortlist(str(query), {k: f"{k.replace('.', ' ')} {t.description}" for k, t in cat.items()}, int(n))
        if not near and server:   # nothing shares a word: the server's first tools, so the worker sees what is there
            near = list(cat)[:int(n)]
        return [f"{cat[k].signature()}: {cat[k].description[:300]}" for k in near]

    def _mcp_call(self, persona: Persona, key: str, arguments: dict) -> str:
        if not persona.allows_mcp(key):
            raise PermissionError(f"{persona.name} may not use MCP tool {key}")
        return self.mcp.call(key, dict(arguments or {}))

    def _recall(self, query: str, k: int = 5) -> list[str]:
        chunks = [t.chunk() for t in self.memory.search(query, 24)] + [f.chunk() for f in self.memory.facts(query, 8)]
        if not chunks:
            return []
        dec = self._safe("recall", lambda: self.jev.gate_context(query, chunks), MemoryDecision(chunks[:k], []))
        return dec.kept[:k]

    def _pick_tier(self, task: Task, persona: Persona, model: dict | None = None) -> TierDecision:
        if self.model_override:
            return TierDecision("strong", None, "--model override")
        if model:   # a blueprint node pinned this turn's model: no tier pick to make
            return TierDecision("strong", None, "node model override")
        if not self.cfg.models.get("fast") or not persona.fast_ok:
            return TierDecision("strong", None, "no fast tier for this persona")
        if self.tier_mode in ("fast", "strong"):
            return TierDecision(self.tier_mode, None, "forced by user")
        if task.history and self._escalated:
            return TierDecision("strong", None, "follow-up to a turn the fast model couldn't finish")
        # Jev down -> persona's own model: a slow right answer beats a fast wrong one
        return self._safe("tier", lambda: self.jev.pick_tier(task.jev_text, persona),
                          TierDecision("strong", None, "jev unavailable"))

    def _jev_cancel(self) -> threading.Event | None:
        """What ends the Jev call this thread is about to make (Jev.cancel_for)."""
        kind = getattr(self._tl, "kind", "llm")
        if kind == "learn":
            return self.learner.cancel_flag()
        return self._cancel if self._running and kind == "llm" else None

    def _check_llm(self) -> LLM:
        """The model that answers the decisions light Jev hands off (jevh/light.py): the quick model when there is one,
        else the model of the persona this thread works for (the default persona's after the turn)."""
        name = getattr(self._tl, "persona", None) or self.current or self.cfg.default_persona
        persona = self.personas.get(name) or self.personas[self.cfg.default_persona]
        return self._llm(persona, "fast" if self.cfg.models.get("fast") else "strong")

    def _llm(self, persona: Persona, tier: str = "strong", model: dict | None = None) -> LLM:
        key = (persona.name, tier, json.dumps(model, sort_keys=True) if model else "")
        with self._llm_lock:  # parallel hand-offs may build the same persona's client at once
            if key not in self._llms:
                # (the thinking level chosen in Settings is laid over every model block that sets none of its own)
                block = with_thinking(self._model_cfg(persona, tier, model), thinking_level(self.cfg.raw),
                                      self.cfg.providers)
                llm = self._llm_factory(replace(persona, model=block))
                for target in (llm, getattr(llm, "fallback", None)):
                    if target is not None and hasattr(target, "on_progress"):
                        target.on_progress = lambda n, thinking=0, tps=0.0, name=persona.name: self.on_event(
                            "progress", {"persona": name, "chunks": n, "thinking": thinking, "tps": round(tps, 1)})
                self._llms[key] = Metered(llm, self._record, self._where, tier,
                                          str(self._model_cfg(persona, tier, model).get("model", "")))
            return self._llms[key]

    def _model_cfg(self, persona: Persona, tier: str = "strong", model: dict | None = None) -> dict[str, Any]:
        """The model block a persona runs on. --model puts every persona on one model
        (testing); a per-turn `model` (a blueprint node's pin) replaces the persona's own model
        with the override over it; the fast tier swaps in config models.fast. The swaps keep the
        persona's own temperature/max_tokens and drop its fallback/Claude-only settings."""
        if self.model_override:
            provider, _, pinned = self.model_override.partition(":")
            swap = {"provider": provider, "model": pinned}
        elif model:
            # the node's pin: the persona's thinking/sampling defaults fill what the override omits,
            # the override's own keys win, and the persona's fallback never survives (an override
            # may bring its own) - the same base as the models.strong swap below
            return {**{k: v for k, v in persona.model.items() if k != "fallback"}, **model}
        elif tier == "fast" and self.cfg.models.get("fast"):
            swap = dict(self.cfg.models["fast"])
        elif self.cfg.models.get("strong"):
            # another machine's models (config.local.yaml): every persona's own model is replaced, its
            # thinking and sampling settings kept
            return {**{k: v for k, v in persona.model.items() if k != "fallback"}, **self.cfg.models["strong"]}
        else:
            return persona.model
        cfg = {k: v for k, v in persona.model.items() if k not in ("fallback", "effort", "thinking", "think",
                                                                   "max_tokens")}
        cfg.update(swap)
        return cfg

    def _safe(self, step: str, fn: Callable[[], Any], fallback: Any) -> Any:
        """Jev down -> degrade (default persona, no skills/memory/collab), never crash. Stopped by the user -> the
        same fallback at once and no error: the turn ends at its next check (run_task), as it did before a Stop could
        cut a Jev call short - only without waiting for the call first."""
        try:
            return fn()
        except light.Skipped:   # light Jev leaves this decision out on purpose: the fallback, and no outage to report
            return fallback
        except SystemOneError as e:
            self.on_event("jev_error", {"step": step, "error": str(e)})
            return fallback
        except Cancelled:
            return fallback
