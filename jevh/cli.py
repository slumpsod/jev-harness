"""Terminal chat for the harness, and the `paragon` command.

    jevh [--as persona] [--project path] [--watch] [--verbose] [--config path]   # chat
    paragon dashboard [--port 8740] [--no-browser]    # the dashboard (python -m jevh.web)
    paragon update [--check]                          # update from GitHub (python -m jevh.update)
    paragon failures | paragon review                    # the failure log, flagged sessions
    paragon skills consolidate [--apply] | paragon skills unmerge <name>  # merge skills that are one job (jevh/consolidate.py)
    paragon notebook                                  # your notebook of ideas and problems
    paragon newsroom                                  # the Newsroom: widgets that follow news and posts (docs/newsroom.md)
    paragon calendar                                 # calendar: tasks the assistant does on a day (docs/architecture/23-calendar.md)
    paragon blueprint                                 # blueprints: workflows of assistants as a node graph (docs/architecture/26-blueprint.md)
    paragon studio new|run|status                     # the studio: big jobs as attempts, measured, fixed; GPU time booked (docs/architecture/27-studio.md)
    paragon home [move]                               # move your own things out of the checkout
    paragon app                                       # the desktop app: the dashboard in a window, a tray icon (docs/devices.md)
    paragon users add|list|password|remove            # accounts that sign in to the dashboard from other devices
    paragon device pair|run|status|pause|resume       # let a hub's assistant use this computer (docs/devices.md)

(`python -m jevh.cli` works the same as `paragon` without installing it.)

Ctrl-C during a turn stops it (model, running code, hand-offs); a worker's question is
asked right here in the terminal. What you type while a task runs is added to its prompt (jevh/interject.py);
a question about progress ("how's it going?") is answered on the side instead. /queue <text> holds a message
for after, /btw <question> asks, /stop stops (Ctrl-C does too), /steer <text> always adds.

/goal <request> runs a long task the S.W.T.E.I.M. way (Start With The End In Mind, jevh/goal.py): the finished
product is described as checkable behaviour first, unclear points are asked about, the plan is worked out backwards
from the end and each step is tested, with up to 600 steps (goal.max_steps). Benched in evals/bench/goal_swteim.py.

/enhance [on|off] turns the prompt enhancer on for the session (jevh/enhance.py): before the worker starts, the
model that will do the task takes one look at your message - clear messages go to it untouched, a vague one is
rewritten from what the conversation already says, and a request that could be two different things is asked about
first. `*` before a message skips the look once. What you typed stays what the turn records. `paragon --enhance` starts
the session with it on (not saved); /enhance on|off is saved (settings.yaml) for the next session too.

Commands: /as <persona> (pin), /auto (let Jev route), /tier auto|fast|strong, /enhance [on|off],
/project <path> (open a project folder; "/project off" closes it), /watch [on|off] (see the
browser tool work in a visible window), /facts, /forget <id>, /usage, /failures [n|kind],
/bad [what was wrong] (the last answer was wrong: logged as a failure for refinement),
/resume [n|list] (continue an interrupted task: stopped, step limit, stalled, crashed),
/flag [note] (flag this session for review), /note <text> (add a note to its flag),
/flags [all] (flagged sessions), /review [id] (a model reviews the flagged session against the notes
and says whether it failed), /verdict failure|not_failure [why] (your own verdict on it),
/idea <text>, /problem <text>, /jot <text> (write it in the notebook), /notebook [ideas|problems|notes|done|all|words]
(list it; /notebook done|reopen|pin|unpin|rm|show <id>),
/personas, /persona approve|activate|delete <name> (personas the harness created), /forge,
/assign [dry] [fresh] (Jev gives each skill a home persona; jevh/tiers.py), /tiers (what Jev reads first),
/skills, /trace, /verbose, /jev (health), /update [check|test|undo|channel [name]] (update the harness from GitHub),
/reset, /quit
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import threading
import time

from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape as esc
from rich.panel import Panel

from . import enhance as enh
from .config import load_config
from .orchestrator import Harness
from . import update
from .notebook import describe as describe_entry, show as show_entry
from .review import ReviewError, describe, show
from .usage import brief

console = Console()


class LineReader:
    """A line typed at the terminal, read without blocking: the loop that waits for a turn asks poll() between
    checks, so what you type while a task runs reaches it. On Windows keys are read one at a time (msvcrt) and
    echoed here; elsewhere the terminal does both and a line shows up once Enter is pressed. With no terminal
    (piped input) there is never a line."""

    def __init__(self) -> None:
        self.buf = ""

    def clear(self) -> None:
        self.buf = ""

    def poll(self) -> str | None:
        if not sys.stdin or not sys.stdin.isatty():
            return None
        if os.name == "nt":
            import msvcrt
            while msvcrt.kbhit():
                ch = msvcrt.getwch()
                if ch in ("\r", "\n"):
                    line, self.buf = self.buf, ""
                    print()
                    return line
                if ch == "\x03":   # Ctrl-C arrives as a key here: it still stops the turn
                    raise KeyboardInterrupt
                if ch in ("\x00", "\xe0"):   # an arrow or function key: the code that follows is not text
                    msvcrt.getwch()
                elif ch == "\x08":
                    if self.buf:
                        self.buf = self.buf[:-1]
                        print("\b \b", end="", flush=True)
                elif ch.isprintable():
                    self.buf += ch
                    print(ch, end="", flush=True)
            return None
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.readline().rstrip("\n")
        return None


def handoff_overlap(tasks) -> tuple[float, float]:
    """(summed hand-off seconds, wall seconds they covered). Nested hand-offs are counted
    inside their parent, so only depth-1 tasks are summed."""
    spans = sorted((t.started, t.finished) for t in tasks if t.depth == 1 and t.finished)
    work = sum(b - a for a, b in spans)
    wall, end = 0.0, float("-inf")
    for a, b in spans:
        if b > end:
            wall += b - max(a, end)
            end = b
    return work, wall


def _indent(task) -> str:
    return "  " * (task.depth + 1)


class Printer:
    """Events arrive from several worker threads at once (parallel hand-offs): printing is
    serialized, and concurrent generation shows as one combined progress line."""

    def __init__(self, verbose: bool = False):
        self.verbose = verbose
        self._lock = threading.Lock()
        self._live: dict[str, tuple[int, int, float]] = {}
        self._ctx_seen: set[tuple] = set()   # context events come every step: each window is said once

    def __call__(self, kind: str, data: dict) -> None:
        with self._lock:
            self._print(kind, data)

    def _print(self, kind: str, data: dict) -> None:
        if kind == "route":
            d = data["decision"]
            top = sorted(d.probabilities.items(), key=lambda kv: -kv[1])[:3]
            alts = "  ".join(f"{k} {v:.2f}" for k, v in top)
            cont = f"  continues={d.continues:.2f}" if d.continues is not None else ""
            if d.replies is not None:
                cont += f" replies={d.replies:.2f}" + (" -> follow-up: last turns go along" if d.follows else "")
            console.print(f"[bold cyan]jev[/] → [bold]{d.persona}[/] ({esc(d.reason)}; conf {d.confidence:.2f})"
                          f"[dim]  {alts}{cont}[/]")
        elif kind == "skills":
            d, t = data["decision"], data["task"]
            if d.skills or self.verbose:
                gate = f" (none {d.none:.2f})" if d.none is not None else ""
                console.print(f"[dim]{_indent(t)}skills: {', '.join(d.skills) or 'none'}{gate}[/]")
        elif kind == "memory":
            d, t = data["decision"], data["task"]
            console.print(f"[dim]{_indent(t)}memory: {len(d.kept)}/{data['candidates']} snippets passed[/]")
        elif kind == "tools":
            d, t = data["decision"], data["task"]
            if d.tools or d.mcp or self.verbose:
                shown = ", ".join(d.tools + d.mcp) or "none"
                console.print(f"[dim]{_indent(t)}tools: {esc(shown)}[/]")
        elif kind == "compact":
            console.print(f"[dim]    {esc(data['persona'])}: context compacted at step {data['step']} "
                          f"(~{data['tokens_before']:,} -> ~{data['tokens_after']:,} tokens"
                          f"; {data.get('full', 0)} steps kept in full, {data.get('notes', 0)} as notes"
                          f"{', %d left out' % data['dropped'] if data.get('dropped') else ''})[/]")
        elif kind == "context":   # (every step) the model's window, once; always when it is too small for the harness
            key = (data["persona"], data.get("window"), data["limit"])
            if key not in self._ctx_seen:
                self._ctx_seen.add(key)
                if data.get("warn"):
                    console.print(f"[yellow]    {esc(data['persona'])}: {esc(data['warn'])}[/]")
                elif self.verbose and data.get("window"):
                    how = "asked LM Studio" if data.get("source") == "lmstudio" else "from config"
                    console.print(f"[dim]    {esc(data['persona'])}: context window {data['window']:,} tokens ({how}); "
                                  f"older steps condense past ~{data['limit']:,}[/]")
        elif kind == "review":
            console.print(f"[dim]    {esc(data['persona'])}: risky project changes - full review ({data.get('tier', 'strong')} model)[/]")
        elif kind == "escalate":
            console.print(f"[yellow]    {esc(data['persona'])}: the fast model's answer was sent back; "
                          f"continuing on {esc(str(data['model']))}[/]")
        elif kind == "progress_check":
            if data["stuck"]:
                console.print(f"[yellow]    {esc(data['persona'])}: progress check at step {data['step']}: "
                              f"going in circles ({data['circles']:.2f}); "
                              f"{'stopping' if data['strike'] >= 2 else 'told to change approach'}[/]")
        elif kind == "verify":
            if data["ok"]:
                console.print(f"[dim]    {esc(data['persona'])}: final() verified "
                              f"({', '.join(k for k in data['checks']) or 'answer'})[/]")
            else:
                verb = "sent back" if data["bounced"] else "accepted with warnings"
                console.print(f"[yellow]    {esc(data['persona'])}: final() {verb}: "
                              + esc(" | ".join(p.splitlines()[0][:140] for p in data["problems"])) + "[/]")
        elif kind == "learned":
            out = data["learned"]
            for f in out.facts:
                console.print(f"[dim]    remembered: {esc(f)}[/]")
            for f in out.retired:
                console.print(f"[dim]    replaced: {esc(f)}[/]")
            if out.skill:
                verb = "learned a new skill (draft; /skills to review)" if out.skill_action == "created" \
                    else "added lessons to"
                console.print(f"[dim]    {verb}: {esc(out.skill)}[/]")
        elif kind == "persona_proposal":
            console.print(f"[dim]    no persona fits this request ({data['similar'] + 1}/{data['needed']} similar "
                          f"ones gathered for a new persona)[/]")
        elif kind == "persona_drafted":
            c = data["created"]
            state = "draft, live: /persona approve|delete " + c.name if c.active else "inactive: " + c.gate.note
            console.print(f"[yellow]    created persona {c.name} ({state})[/]")
        elif kind == "persona_skipped":
            console.print(f"[dim]    persona not created: {esc(data['reason'])}[/]")
        elif kind == "learn_error":
            console.print(f"[yellow]    learning skipped: {esc(data['error'][:160])}[/]")
        elif kind == "collab":
            d, t = data["decision"], data["task"]
            if d.suggested:
                console.print(f"{_indent(t)}[magenta]collab suggested:[/] {', '.join(d.suggested)}"
                              f"[dim] (complexity {d.complexity:.2f})[/]")
        elif kind == "swap":
            gone = ", ".join(data["unloaded"]) or "nothing"
            console.print(f"[magenta]    LM Studio: unloaded {esc(gone)} -> loaded {esc(data['loaded'])} "
                          f"({data['seconds']:.0f}s)[/]")
        elif kind == "tier":
            d, t = data["decision"], data["task"]
            color = "green" if d.tier == "fast" else "blue"
            console.print(f"[dim]{_indent(t)}tier: [{color}]{d.tier}[/{color}] ({esc(d.reason)})[/]")
        elif kind == "start":
            t = data["task"]
            console.print(f"[dim]{_indent(t)}{t.to} working on {esc(str(data['model']))}[/]")
        elif kind == "request":
            t = data["task"]
            if data["approved"]:
                console.print(f"{_indent(t)}[green]↳ {t.requester} → {t.to}:[/] {esc(' '.join(t.text.split())[:120])}")
            else:
                console.print(f"{_indent(t)}[red]✗ {t.requester} → {t.to} refused:[/] {esc(data['reason'])}")
        elif kind == "code":
            first = data["code"].strip().splitlines()[0][:100] if data["code"].strip() else ""
            tag = esc("[" + data["persona"] + " step " + str(data["step"]) + "]")
            console.print(f"[dim]    {tag} {esc(first)}[/]")
            if self.verbose:
                console.print(Panel(data["code"], title="code", border_style="dim"))
        elif kind == "output":
            if self.verbose or data["error"]:
                style = "red" if data["error"] else "dim"
                console.print(Panel(data["output"][-1500:] or "(no output)", title="output",
                                    border_style=style))
        elif kind == "done":
            t, r = data["task"], data["result"]
            self._live.pop(t.to, None)
            if t.depth > 0:
                console.print(f"[dim]{_indent(t)}{t.to} finished ({r.stopped}, {r.steps} steps, "
                              f"{t.finished - t.started:.0f}s)[/]")
        elif kind == "progress":
            self._live[data["persona"]] = (data["chunks"], data.get("thinking", 0), data.get("tps", 0))
            line = " | ".join(f"{p} {n} tok ({t} think){f' {r:.0f} tok/s' if r else ''}" for p, (n, t, r) in self._live.items())
            console.print(f"[dim]    generating: {esc(line)}[/]", end="\r")
        elif kind == "unwaited":
            t, r = data["task"], data["result"]
            console.print(f"[yellow]{_indent(t)}{t.to} never waited on a hand-off ({r['status']}); "
                          f"kept its {len(r['artifacts'])} artifact(s)[/]")
        elif kind == "jev_error":
            console.print(f"[yellow]jev unavailable during {data['step']}; degrading ({esc(data['error'][:120])})[/]")
        elif kind == "failure":
            f = data["failure"]
            if f["source"] in ("jev", "model", "hook") or self.verbose:   # the harness's own are shown above
                console.print(f"[yellow]    failure logged #{f['id']} ({f['source']}: {esc(f['kind'])}): "
                              f"{esc(f['summary'][:140])}[/]")
        elif kind == "hook_error":
            console.print(f"[red]    failure hook {esc(data['hook'])} broke on {data['event']}: "
                          f"{esc(data['error'][:160])}[/]")
        elif kind == "steer":
            console.print(f"[green]    heard you at step {data['step']}:[/] {esc(data['text'][:120])}")
        elif kind == "redirect":
            console.print(f"[yellow]    cut the model's reply to hear you (step {data['step']}; nothing in it ran)[/]")
        elif kind == "interject":
            o = data["outcome"]
            if o == "corrected":
                console.print("[green]  → added to the running task's prompt:[/] it hears you with its next step")
            elif o == "queued":
                console.print(f"[cyan]  → queued: it runs after this one ({len(data.get('queue') or [])} waiting)[/]")
            elif o == "status":
                console.print(f"[cyan]  → {esc(data['answer'])}[/]")
            elif o == "stopped":
                console.print("[yellow]  → stopping...[/]")
        elif kind == "say":
            console.print(f"[bold cyan]  {esc(data['persona'])}:[/] {esc(data['text'])}")
            for f in data.get("files") or []:
                console.print(f"[cyan]    file: {esc(f)}[/]")
        elif kind == "work":   # what the task has made so far, for "how's it going?" (jevh/show_work.py)
            for f in data.get("files") or []:
                console.print(f"[cyan]    so far: {esc(f)}[/]")
        elif kind == "resuming":
            console.print(f"[cyan]  continuing the turn that was cut off at step {data.get('step')}:[/] "
                          f"{esc(data['task'][:120])}")
        elif kind == "aside" and data.get("source") == "model":
            console.print(f"[cyan]  → {esc(data['answer'])}[/] [dim]({data.get('seconds', 0)}s)[/]")
        elif kind == "queued":
            console.print(f"[cyan]  kept for after: {esc(' | '.join(data.get('texts') or []))}[/]")
        elif kind == "cancel" and data.get("dropped"):
            console.print(f"[yellow]  dropped {len(data['dropped'])} waiting message(s): "
                          f"{esc(' | '.join(data['dropped'])[:200])}[/]")


def show_problems(h, limit: int = 8) -> None:
    """Personas and skills that were skipped (or loaded with a warning) because they can't be used."""
    probs = h.problems()
    for p in probs[:limit]:
        what = "skipped" if p.get("skipped") else "warning"
        console.print(f"[yellow]{what}: {p['kind']} {esc(p['name'])}[/] [dim]{esc(p['path'])}[/] {esc(p['error'])}")
    if len(probs) > limit:
        console.print(f"[yellow]... and {len(probs) - limit} more[/] [dim](the dashboard's Settings, Status lists them all)[/]")


def notebook_chat(h, cmd: str, arg: str) -> None:
    """/idea /problem /jot <text> write an entry (tied to this session); /notebook lists and changes them."""
    arg = arg.strip()
    nb = h.notebook
    if cmd in ("idea", "problem", "jot"):
        if not arg:
            console.print(f"usage: /{cmd} <text>")
            return
        e = nb.add(arg, "note" if cmd == "jot" else cmd, session=h.session)
        console.print(f"[green]#{e['id']}[/] {e['kind']} written in the notebook [dim](/notebook to see it)[/]")
        return
    word, _, rest = arg.partition(" ")
    if word in ("done", "reopen", "pin", "unpin", "rm", "show"):
        if not rest.strip().isdigit():
            console.print(f"usage: /notebook {word} <id>")
            return
        e = nb.get(int(rest))
        if e is None:
            console.print(f"no entry #{esc(rest.strip())}")
        elif word == "show":
            console.print(esc(show_entry(e)))
        elif word == "rm":
            nb.delete(e["id"])
            console.print(f"deleted #{e['id']}")
        else:
            change = {"done": {"status": "done"}, "reopen": {"status": "open"}, "pin": {"pinned": True},
                      "unpin": {"pinned": False}}[word]
            console.print(esc(describe_entry(nb.update(e["id"], **change))))
        return
    kinds = {"ideas": "idea", "idea": "idea", "problems": "problem", "problem": "problem", "notes": "note", "note": "note"}
    status = "done" if word == "done" else None if word == "all" else "open"
    query = arg if arg and word not in kinds and word not in ("done", "all") else None
    entries = nb.list(status=status, kind=kinds.get(word), query=query, limit=50)
    for e in entries:
        console.print(esc(describe_entry(e)))
    c = nb.counts()
    console.print(f"[dim]open: {c['idea']} ideas, {c['problem']} problems, {c['note']} notes; {c['done']} done[/]"
                  if c["all"] else "the notebook is empty (/idea, /problem or /jot to start it)")


def assignment_lines(done: list) -> list[str]:
    """What /assign did, one line per skill; the skills that fit no persona last."""
    if not done:
        return ["every skill already has a home (/assign fresh looks at them all again)"]
    out = [f"{a.skill} -> {', '.join(a.personas)} ({a.by})" for a in done if a.personas]
    for a in done:
        if not a.personas:
            what = (f"drafted {a.created}, which did not go live" if a.created else "would get a new persona" if a.orphan
                    else "no clear home")
            out.append(f"{a.skill} -> second tier for everyone: {what}" + (f" (none {a.none:.2f})" if a.none is not None else ""))
    return out


def tier_lines(h) -> list[str]:
    """What Jev reads first, for each persona, and what waits behind it."""
    first, back = h._persona_shelves()
    out = [f"personas read first: {', '.join(first)}", f"personas behind them: {', '.join(back) or 'none'}"]
    if not h.tiers.started():
        return out + ["skills: not assigned yet, every persona reads all it is allowed (run /assign)"]
    for name, p in h.personas.items():
        shelves = h.tiers.skill_shelves(p, h.roster) or ([], [])
        out.append(f"{name}: reads {len(shelves[0])} skills first ({', '.join(shelves[0]) or 'none'}); {len(shelves[1])} behind them")
    return out


def read_answer(q: dict, console) -> str:
    """The reply typed at the terminal for a question (hidden when it is a secret one), or "(no answer)" when nobody
    is at the terminal: `paragon -c` started by a script has no terminal, and the EOF there must not kill the turn."""
    try:
        reply = getpass.getpass("answer (hidden) › ") if q.get("secret") else input("answer › ")
    except EOFError:
        console.print("[dim]  nobody is at the terminal: answering (no answer)[/]")
        return "(no answer)"   # (what an empty reply already answers with)
    return reply.strip() or "(no answer)"


def assign_main(argv: list[str]) -> int:
    """`paragon assign [--dry-run] [--fresh] [--no-create]`: give every skill its home persona."""
    ap = argparse.ArgumentParser(prog="paragon assign", description=assign_main.__doc__)
    ap.add_argument("--dry-run", action="store_true", help="say where each would go; write nothing and draft no persona")
    ap.add_argument("--fresh", action="store_true", help="look at every skill again, not just the new ones")
    ap.add_argument("--no-create", action="store_true", help="leave a skill that fits nothing in the second tier, no new persona")
    a = ap.parse_args(argv)
    h = Harness()
    print("\n".join(assignment_lines(h.assign_skills(a.fresh, not a.no_create, a.dry_run))))
    return 0


def subcommand(name: str):
    """`jevh <name> ...` -> that module's main(argv), imported only when used (the dashboard needs fastapi)."""
    if name == "assign":
        return assign_main
    if name in ("dashboard", "web"):
        from .web.__main__ import main
    elif name == "update":
        main = update.main
    elif name == "failures":
        from .failures import main
    elif name == "training":
        from .training import main
    elif name == "review":
        from .review import main
    elif name == "skills":
        from .consolidate import main
    elif name == "notebook":
        from .notebook import main
    elif name == "newsroom":
        from .newsroom import main
    elif name == "calendar":
        from .calendar import main
    elif name == "blueprint":
        from .blueprint import main
    elif name == "studio":
        from .studio import main
    elif name == "home":
        from .home import main
    elif name == "context":
        from .context import main
    elif name == "engine":
        from .engine import main
    elif name == "users":
        from .accounts import main
    elif name == "device":
        from .devices.agent import main
    elif name == "app":
        from .app import main
    else:
        return None
    return main


def main(argv: list[str] | None = None) -> int | None:
    argv = sys.argv[1:] if argv is None else argv
    if argv and (sub := subcommand(argv[0])):
        return sub(argv[1:])
    ap = argparse.ArgumentParser(prog="paragon", epilog="other commands: paragon dashboard | app | users | device | update | home | failures | review | skills | context | engine "
                                                      "(each takes --help)")
    ap.add_argument("--config")
    ap.add_argument("--as", dest="pin", help="pin a persona (skip routing)")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("-c", "--command", help="run one message and exit")
    ap.add_argument("--tier", choices=["auto", "fast", "strong"], default="auto",
                    help="model tier: Jev decides per task (auto), or force one")
    ap.add_argument("--model", help="put every persona on one model for testing, e.g. lmstudio:qwen3-4b")
    ap.add_argument("--project", help="open a project folder for personas with the project tool")
    ap.add_argument("--watch", action="store_true", help="show the browser tool's window with Jev's picks outlined")
    ap.add_argument("--enhance", nargs="?", const="on", default=None, choices=["on", "off"], metavar="on|off",
                    help="the prompt enhancer (jevh/enhance.py): the task's model takes one look at your message "
                         "before the worker starts. This run only: /enhance on|off saves it for the next session")
    ap.add_argument("--update", action="store_true", help="same as: paragon update")
    a = ap.parse_args(argv)
    if a.update:
        return update.main([])

    printer = Printer(a.verbose)
    h = Harness(load_config(a.config), on_event=printer, model_override=a.model)
    h.tier_mode = a.tier
    if a.project:
        h.set_project(a.project)
    if a.watch:
        h.watch_browser = True
    if a.enhance:
        h.set_enhance(a.enhance, persist=False)
    pin = a.pin
    last = None
    hints: list[int] = []   # the typing hint is shown once per session

    def run(msg: str, resume_path: str | None = None, resuming: bool = False) -> None:
        """The turn runs on a thread so this one can answer ask_user() questions, and Ctrl-C
        stops the turn instead of abandoning it."""
        nonlocal last
        box: dict = {}

        def go() -> None:
            try:
                box["r"] = h.resume(resume_path) if resuming else h.turn(msg, force=pin)
            except BaseException as e:  # noqa: BLE001 - re-raised below in the main thread
                box["e"] = e

        worker = threading.Thread(target=go, daemon=True)
        worker.start()
        asked: set[str] = set()
        reader = LineReader()
        if a.command is None and sys.stdin and sys.stdin.isatty() and not hints:
            hints.append(1)   # once a session
            console.print("[dim]  (what you type is added to the running task's prompt · /queue to run it after · "
                          "/btw to ask how it is going · /stop · Ctrl-C stops it)[/]")
        while worker.is_alive():
            try:
                worker.join(0.2)
                for q in h.pending_questions():
                    if q["id"] in asked:
                        continue
                    asked.add(q["id"])
                    reader.clear()
                    opts = f"  [{' / '.join(q['options'])}]" if q["options"] else ""
                    console.print(f"\n[bold magenta]{esc(q['persona'])} asks:[/] {esc(q['question'])}{esc(opts)}")
                    h.answer(q["id"], read_answer(q, console))
                said = reader.poll() if not h.pending_questions() else None
                if said and said.strip():   # a message for the running task (jevh/interject.py)
                    res = h.interject(said)
                    if res["outcome"] == "idle":   # the turn ended as it was typed: it is the next request
                        h.enqueue(res["text"] or said)
                    elif res["outcome"] in ("refused", "empty"):
                        console.print(f"[yellow]  {esc(res.get('reason') or 'nothing to send')}[/]")
            except KeyboardInterrupt:
                if h.cancel():
                    console.print("[yellow]stopping... (the model, running code and hand-offs)[/]")
        if "e" in box:
            raise box["e"]
        last = box["r"]
        console.print(Panel(Markdown(last.answer or "(empty)"),
                            title=f"{last.persona}" + (" (stopped)" if last.cancelled else ""),
                            subtitle=f"{last.seconds:.1f}s · {brief(last.usage)}" if last.usage
                            else f"{last.seconds:.1f}s · jev calls {len(last.trace)}",
                            border_style="cyan"))
        for art in last.artifacts:
            console.print(f"  [green]artifact:[/] {esc(art)}")
        if last.checkpoint:
            console.print("  [yellow]This task can be resumed: /resume[/]")
        work, wall = handoff_overlap(last.tasks)
        if work:
            console.print(f"  [dim]hand-offs: {work:.0f}s of work in {wall:.0f}s wall "
                          f"(parallel saved {work - wall:.0f}s)[/]")
        nxt = h.take_queued()   # a request sent while this one ran: its turn now
        if nxt is not None and a.command is None:
            console.print(f"\n[bold]next, from what you sent while it ran:[/] {esc(nxt)}")
            run(nxt)

    if a.command:
        run(a.command)
        h.wait_learning()
        return

    console.print(f"[bold]Paragon[/] · session {h.session} · personas: {', '.join(h.personas)}"
                  f" · skills: {len(h.roster)}  [dim](/help for commands)[/]")
    show_problems(h)
    while True:
        try:
            msg = input("\nyou › ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not msg:
            continue
        if msg.startswith("/"):
            cmd, _, arg = msg[1:].partition(" ")
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd == "as":
                if arg not in h.personas:
                    console.print(f"unknown persona; choose from {', '.join(h.personas)}")
                else:
                    pin = arg
                    console.print(f"pinned to {pin} (/auto to let Jev route)")
            elif cmd == "tier":
                if arg in ("auto", "fast", "strong"):
                    h.tier_mode = arg
                console.print(f"tier: {h.tier_mode} (fast model: {h.cfg.models.get('fast', {}).get('model', 'none')})")
            elif cmd == "project":
                try:
                    h.set_project(None if arg.strip() in ("", "off", "close") else arg.strip())
                    console.print(f"project: {h.project or 'none'}")
                except NotADirectoryError as e:
                    console.print(f"[red]not a folder: {esc(str(e))}[/]")
            elif cmd == "watch":
                h.watch_browser = not h.watch_browser if arg.strip() not in ("on", "off") else arg.strip() == "on"
                console.print(f"watch browser: {'on (a visible window from the next task)' if h.watch_browser else 'off'}")
            elif cmd == "enhance":
                try:
                    want = arg.strip().lower()
                    state = h.set_enhance(want if want in ("on", "off") else not enh.settings(h.cfg.raw)["enabled"])
                    console.print(f"enhance: {'on (the next message gets one look from the model; settings.yaml keeps it)' if state else 'off (your words go to the worker as typed)'}")
                except (ValueError, OSError) as e:
                    console.print(f"[red]{esc(str(e))}[/]")
            elif cmd == "resume":
                found = h.resumable(10)
                if not found:
                    console.print("nothing to resume")
                elif arg.strip().isdigit() or not arg.strip():
                    pick = found[int(arg) - 1 if arg.strip().isdigit() else 0]
                    console.print(f"resuming {pick['persona']} (step {pick['step']}, {pick['stopped']}): "
                                  f"{esc(pick['task'][:100])}")
                    run("", pick["path"], True)
                if found and arg.strip() == "list":
                    for i, x in enumerate(found, 1):
                        console.print(f"  {i}. {x['persona']} step {x['step']} ({x['stopped']}): {esc(x['task'][:90])}")
            elif cmd == "usage":
                day = time.time() - 86400
                for label, s in (("this session", h.usage.summary(h.session)),
                                 ("last 24h", h.usage.summary(since=day)),
                                 ("last 7 days", h.usage.summary(since=time.time() - 7 * 86400))):
                    console.print(f"[bold]{label}[/] ({s['turns']} turns): {esc(brief(s))}")
                s = h.usage.summary(since=time.time() - 7 * 86400)
                for m, v in s["by_model"].items():
                    console.print(f"  [dim]{esc(m)}: {v['calls']} calls, {v['input']:,} in / {v['output']:,} out "
                                  f"({v['thinking']:,} thinking), {v['seconds']:.0f}s[/]")
            elif cmd == "bad":
                # /bad [what was wrong]: the last answer was wrong - logged as a failure for the refinement loop
                row = h.flag(arg)
                console.print(f"logged as failure #{row['id']} (user_flagged); `python -m jevh.refine groups` lists it"
                              if row else "no answer to flag yet")
            elif cmd == "failures":
                # /failures [n | kind]: the latest logged failures (python -m jevh.failures exports them)
                n, kind = (int(arg), None) if arg.strip().isdigit() else (15, arg.strip() or None)
                rows = h.failures.list(kind=kind, limit=n)
                for f in reversed(rows):
                    when = time.strftime("%m-%d %H:%M", time.localtime(f["ts"]))
                    console.print(f"[bold]#{f['id']}[/] [dim]{when}[/] {f['source']}: [yellow]{esc(f['kind'])}[/] "
                                  f"[dim]{esc(f['persona'] or '-')}[/] {esc(f['summary'][:120])}")
                counts = h.failures.counts()["by_kind"]
                console.print(("open: " + ", ".join(f"{k} {v}" for k, v in counts.items())) if counts
                              else "no failures logged")
            elif cmd in ("flag", "note"):
                if cmd == "note" and not arg.strip():
                    console.print("usage: /note <what went wrong>")
                    continue
                f = h.review.flag(h.session, arg.strip())
                console.print((f"note added to this session's flag (#{f['id']}, {len(f['notes'])} notes)" if cmd == "note"
                               else f"session {h.session} flagged for review (#{f['id']}, {len(f['notes'])} notes)")
                              + ("" if arg.strip() else "; /note <text> to say what went wrong"))
            elif cmd == "flags":
                flags = h.review.reviews.list(status=None if arg.strip() == "all" else "open") + \
                    ([] if arg.strip() == "all" else h.review.reviews.list(status="decided"))
                for f in sorted(flags, key=lambda f: -f["updated"]):
                    console.print(esc(describe(f)))
                if not flags:
                    console.print("no flagged sessions (/flag to flag this one)")
            elif cmd == "review":
                f = h.review.reviews.resolve(arg) if arg.strip() else h.review.reviews.find(h.session)
                if f is None:
                    console.print("not flagged: /flag [note] first" if not arg.strip() else f"no flag {esc(arg)}")
                    continue
                try:
                    with console.status(f"reviewing session {f['session']}..."):
                        f = h.review.run(f["id"])
                    console.print(esc(show(f)))
                except (ReviewError, ValueError, KeyError) as e:
                    console.print(f"[red]review failed: {esc(str(e))}[/]")
                except KeyboardInterrupt:
                    console.print("[yellow]review abandoned[/]")
                except Exception as e:  # noqa: BLE001 - a model error must not end the chat
                    console.print(f"[red]review failed: {type(e).__name__}: {esc(str(e)[:300])}[/]")
            elif cmd == "verdict":
                verdict, _, why = arg.strip().partition(" ")
                f = h.review.reviews.find(h.session)
                if verdict not in ("failure", "not_failure"):
                    console.print("usage: /verdict failure|not_failure [why]")
                elif f is None:
                    console.print("not flagged: /flag [note] first")
                else:
                    console.print(esc(show(h.review.decide(f["id"], verdict, why.strip()))))
            elif cmd in ("idea", "problem", "jot", "notebook"):
                notebook_chat(h, cmd, arg)
            elif cmd == "facts":
                for f in h.memory.facts(None, 50):
                    console.print(f"[bold]{f.id}[/] {esc(f.chunk())}")
            elif cmd == "forget":
                if arg.strip().isdigit():
                    h.memory.retire_fact(int(arg))
                    console.print(f"forgot fact {arg.strip()}")
            elif cmd == "auto":
                pin = None
                console.print("Jev routes again")
            elif cmd == "personas":
                for n, p in h.personas.items():
                    tag = " [yellow](draft: created by the harness; /persona approve|delete " + n + ")[/]" if p.draft else ""
                    console.print(f"[bold]{n}[/]{tag} ({p.model.get('provider')}:{p.model.get('model')}) — {esc(p.description)}")
                for p in h.forge.drafts():
                    if p.name not in h.personas:
                        console.print(f"[bold]{p.name}[/] [yellow](inactive: {esc(p.source[-120:])}; "
                                      f"/persona activate|delete {p.name})[/] — {esc(p.description)}")
                if h.forge.pending():
                    console.print(f"[dim]{len(h.forge.pending())} request(s) no persona fit, waiting for similar ones[/]")
            elif cmd == "persona":
                action, _, name = arg.strip().partition(" ")
                name = name.strip()
                if action not in ("approve", "activate", "delete") or name not in {p.name for p in h.forge.drafts()}:
                    console.print("usage: /persona approve|activate|delete <name> (a created persona; see /personas)")
                else:
                    getattr(h.forge, action)(name)
                    if pin == name and action == "delete":
                        pin = None
                    h.reload_personas()
                    console.print(f"{action}: {name}")
            elif cmd == "forge":
                with console.status("checking learned skills for one no persona wants..."):
                    made = h.forge_sweep()
                console.print(", ".join(f"created {m.name}" for m in made) or "no learned skill needed a new persona")
            elif cmd == "assign":
                with console.status("asking Jev where each skill belongs..."):
                    done = h.assign_skills(fresh="fresh" in arg, dry_run="dry" in arg)
                for line in assignment_lines(done):
                    console.print(esc(line))
            elif cmd == "tiers":
                for line in tier_lines(h):
                    console.print(esc(line))
            elif cmd == "skills":
                for s in h.roster.values():
                    tag = " [yellow](draft: learned, not reviewed)[/]" if s.draft else ""
                    console.print(f"[bold]{s.name}[/]{tag} — {esc(s.description)}")
            elif cmd == "trace":
                console.print_json(json.dumps(last.trace if last else [], default=str))
            elif cmd == "verbose":
                printer.verbose = not printer.verbose
                console.print(f"verbose {'on' if printer.verbose else 'off'}")
            elif cmd == "jev":
                try:
                    console.print_json(json.dumps(h.jev.client.health()))
                except Exception as e:  # noqa: BLE001
                    console.print(f"[red]{esc(str(e))}[/]")
            elif cmd == "update":
                # /update [check | test | undo]: see jevh/update.py
                sub = arg.strip()
                try:
                    if sub.startswith("channel"):
                        name = sub[len("channel"):].strip()
                        if name:
                            was = update.get_channel()
                            update.set_channel(name)
                        with console.status("checking GitHub..."):
                            st = update.check()
                        if name and st["error"]:
                            update.set_channel(was)
                            console.print(f"[red]channel not changed: {esc(st['error'])}[/]")
                        else:
                            console.print(f"channel: {esc(str(st['channel']))} ({esc(str(st['upstream']))}); "
                                          f"available: {esc(', '.join(st['channels']))}")
                        continue
                    if sub == "undo":
                        st = update.check(fetch=False)
                        if not st["previous"]:
                            console.print("nothing to undo")
                            continue
                        if input(f"go back to {st['previous']['sha']}? [y/N] ").strip().lower() not in ("y", "yes"):
                            continue
                        with console.status("going back..."):
                            r = update.undo()
                    else:
                        with console.status("checking GitHub for updates..."):
                            st = update.check()
                        console.print(esc(update.describe(st)))
                        if sub == "check" or not st["can_update"]:
                            continue
                        if input(f"update to {st['latest']['sha']} now? [y/N] ").strip().lower() not in ("y", "yes"):
                            continue
                        with console.status("updating, then running the tests..." if sub == "test" else "updating..."):
                            r = update.apply(test=sub == "test")
                    console.print(f"[green]{esc(update.done(r))}[/]" + (" (/quit, then start jevh again)" if r.get("to") != r.get("from") else ""))
                except update.UpdateError as e:
                    console.print(f"[red]{'undo' if sub == 'undo' else 'update'} failed: {esc(str(e))}[/]")
            elif cmd == "goal":
                if not arg.strip():
                    console.print("usage: /goal <request>  (a long task: described end to end first, then built backwards)")
                    continue
                run(msg)
            elif cmd == "reset":
                mode, project, watch = h.tier_mode, h.project, h.watch_browser
                old = h
                h = Harness(h.cfg, on_event=printer, model_override=a.model)
                old.close()   # (the new session is in: the old harness would else keep its MCP servers running)
                h.tier_mode, h.project, h.watch_browser = mode, project, watch
                console.print(f"new session {h.session}")
            else:
                console.print(__doc__)
            continue
        run(msg)


if __name__ == "__main__":
    sys.exit(main())
