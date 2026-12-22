# 26. Blueprints: workflows of assistants, drawn as a node graph

The dashboard's **Blueprint** page is a canvas: place assistants as nodes, describe the part each one plays, wire them into an
order, and run the team with a request. A saved team can itself be used as one node of another blueprint — a **block** — so a
workflow can nest. This page is what happens between the drawing and the answer. Source: [jevh/blueprint.py](../../jevh/blueprint.py).
Function names are given instead of line numbers: search for them.

```mermaid
flowchart LR
  PAGE["Blueprint page<br/>index.html: renderBlueprint, renderBpEditor"] -->|"POST /api/blueprint/save, run, stop, delete"| API["web/server.py<br/>blueprint_* routes"]
  CLI["paragon blueprint<br/>blueprint.main"] --> STORE
  WORKER["a worker in the chat<br/>tools/blueprint.py: create, update, ..."] -->|"JEVH_BLUEPRINT_DB: the workspace's store"| STORE
  API --> STORE[("workspace/blueprint.db<br/>blueprints, runs, meta")]
  API -->|"run_now: queue"| RUN["Runner (one blueprint at a time)"]
  RUN -->|"Hub._run_blueprint"| RB["blueprint.run_blueprint"]
  RB -->|"Hub._factory(on_event): one new session for the team"| H["Harness.turn per node, in order"]
  RB -->|"blueprint_step event per node"| PAGE
  RUN -->|"finish_run: status, answer, session, node log"| STORE
  RUN -->|"publish blueprint, blueprint_done"| PAGE
  PAGE -->|"Open session: /api/history/session/load"| HIST["History: the team's session"]
```

## The graph

A blueprint is nodes and wires. A node is an **agent** (an assistant, pinned by name or left to Jev to route as for any request,
with a title and a description — the part it plays) or a **block** (another saved blueprint, used as one node). An agent node may
also carry a **`model`** block — `{provider, model}` required, plus any of `think`, `effort`, `thinking`, `temperature`,
`max_tokens`, `context_length`, `native_tools`, `extra`, `fallback` optional — pinning what that node's turns run on, over Jev's
tier pick and the global `models.strong`/`models.fast` swaps (see *Running a team* for the resolution order); a block node cannot
carry one (its inner blueprint's nodes carry their own). A wire `a -> b`
means *b works after a, and sees what a produced*. `order` is the topological sequence a run follows: every node after the nodes
wired into it; a graph that loops back on itself is refused there, with the nodes that are stuck named. Every save also goes
through `Blueprints.save`, which checks the node ids, the wires between nodes that exist, the blocks that are saved, and — via
`_check_no_cycle` — that a blueprint cannot end up inside itself even through blocks.

## What is stored

`workspace/blueprint.db` (SQLite, WAL, shared by every process on the workspace):

| Table | Holds |
|---|---|
| `blueprints` | name, description, the graph as JSON (`nodes` — every node carries its `model`, `null` when the node pins none — `edges`), `is_block` (may be used as a node of another blueprint), created, updated |
| `runs` | per run: the request, started and finished, `status`, the `session` the team worked in, the final answer (cut at `answer_cap`), an error, seconds, and the node log as JSON: per node its id, title, `status`, answer, error, seconds — and for a block node, its sub-run's log |
| `meta` | `rev` (goes up on every change, by any process: a page holding the last one knows nothing changed) |

A run is `queued`, then `running`, then `ok`, `error`, `cancelled` (Stop), or `interrupted`. Every process doing runs beats them
(`Runner._heart` every 30 s, the command line's `run` too); `Blueprints.reap` ends as `interrupted` any queued or running run
not beaten for three minutes: its dashboard was restarted or crashed. Stop also cancels a run still waiting in the queue.

## Running a team

`run_blueprint` is one team at work in **one session of its own** (History lists it; the page's *Open session* carries on in the
chat). For each node, in `order`: the worker gets a turn (`_node_prompt`) whose prompt says the request, its own description, and
what the nodes wired into it produced (each cut at `context_cap`). The node's persona is pinned for that turn
(`Harness.turn(force=...)`), so the team really is the assistants you placed. When the node carries a `model`, that turn also gets
`Harness.turn(..., model=node["model"])`: the model each turn runs on resolves in this order —

1. the `--model provider:model` CLI/dashboard flag (the harness's `model_override`) — wins over everything;
2. the node's own `model` pin (this feature): the tier event says *"node model override"*, and the block is the persona's own
   model minus its `fallback`, with the pin merged over it — so the persona's thinking/sampling defaults fill whatever the pin
   omits and the pin's explicit `think`/`effort`/`max_tokens`/`extra` win;
3. otherwise the tier pick (Jev, `tier_mode`, escalation, the persona's `fast_ok`) decides fast or strong: fast swaps in
   `models.fast`, strong swaps in `models.strong` (the persona's model minus `fallback`, the swap over it), else the persona's
   own model;
4. in every case the Settings thinking level is laid over the resolved block unless the block sets its own.

The lead's turns carry the lead node's pin the same way; the **check** turn keeps the default resolution (no pin — it is the
run's independent gate), and a hand-off sub-task resolves as it always did. Nobody is there to answer a worker's questions:
`Harness.answer` answers as cron does ("use your best judgment"). A node that fails skips only what is downstream of it
(`on_fail: skip`, the default): the other branches go on, the skipped nodes are logged `skipped`, and the run's status is
`error`, naming the node and what was skipped after it (with `on_fail: stop` the first failure ends the team). Stop
cancels every node left. A **block** node runs
the blueprint it points at recursively, in the team's session (`depth < 4`), and hands its answer on like any other node. The
whole team is measured against `blueprint.timeout_minutes` from its own start; Stop cancels every node left, and they are
logged as cancelled. `Runner` runs one blueprint at a time on a thread of its own (local models serve one team well, not
several); queued runs wait their turn, and `stop_run` ends the running one.

## Working as a team, and the check

Two things were added after a research pass on how multi-agent systems succeed and fail (2026-12-18; sources below).

**The team's folder and notes.** Every run has one folder, `<session>/team/`, and every worker is told to put what it
makes there, to read `team/TEAM.md` first (the decisions the workers before it made: style, names, paths, assumptions)
and to add its own before it finishes (`_team_rules`). A worker that cannot do its part as described does what it can and
starts its answer with `BLOCKED:` and what it assumed; its step is marked `blocked`, and the workers after it and the
check see it. Workers that make hidden decisions apart, each reasonable, that do not fit together are one of the commonest
ways a team fails (Cognition, "Don't build multi-agents"; the MAST taxonomy's inter-agent misalignment, ~32% of failures).

**The team board** (`jevh/team_board.py`; `board` option, on by default, only with `parallel` over 1). `TEAM.md` helps whoever
starts after it was written; those at work at the same moment used to settle the same names and formats apart. So each run
has a `Board` and each worker a `Seat` at it (`h.team`, `worker.team`; the lead worker of the turn only, not its hand-offs):

- Its task ends with who else is at work and their parts, how the board works, and the notes already on it (`Seat.brief`).
- `team_say("...", files=[...])` in the REPL puts up a numbered note (600 characters, 12 notes a worker) and claims files.
- The others get unread notes at the end of their conversation before their next model call (`Worker._hear_team`). It is not
  the user's message path: nothing is cut off, the request does not change, and the note says who wrote it. If two notes
  disagree, the lower number holds. A `final()` over unread notes is held once.
- **Same file.** Before a worker's code runs, the files it plainly writes over are read from it (`writes`, Python's `ast`). If
  one belongs to somebody still at work, the code is not run, once: sent again, it runs. A write the code does not show
  is seen after it (the folder before and after the step), and both are told.

Later waves and a lead's next round start with the board's notes too; a block's workers speak from the block's seat. The page
shows the notes above **Activity** and in **Results** (`runs.board`). No model call is made for any of it.

**Done means.** With `blueprint.accept` on (off by default; a blueprint's own `accept` option overrides it), each worker's prompt says up front what the check will look at (every requirement in the request, its part, that the files exist) and asks it to check its own part against what it made before it finishes (`ACCEPTANCE`). Measured 2026-12-18 (arms `check` vs `accept`, 4 cases x 2): both 8/8, the check asked for no redo in either, and `accept` took a median 38 s against 27 s (+2 model calls), so it is off until a case shows a gain (the bench cases already pass without it).

**The check.** With `blueprint.check` on (the default), when every worker is done a checker turn reads the request, each
worker's part, the last answers and the team's folder, and answers `VERDICT: PASS` or `VERDICT: FIX <worker>` with what is
wrong (`_check_prompt`, `_verdict`). A FIX redoes that worker, told what the check found and what it answered before, and
every worker after it, then checks again, at most `blueprint.check_retries` times (1). A check still failing after that
does not hide the work: the run ends `ok` and its answer ends `[Check] not met (<worker>, after 1 redo): ...`. The check
is one step in the run's log (`__check__`); only the top blueprint is checked, not each block. Why a check rather than a
lead that runs everything: a verifier is the cheapest well-measured gain (MAST: +15.6% from an objective verification
step on ProgramDev; a centralized lead also contained error amplification to 4.4x against 17.2x for independent agents,
Google/MIT 2512.08296), while a full orchestrator costs ~3-4x the turns, which on one local GPU is wall-clock time.

**What the research says a team is for** (and what the `blueprint-teams` skill now tells the worker): teams pay off when
the parts are different jobs or can be done apart; on tightly coupled, sequential work (most coding) one assistant often
does better than several at the same budget (2512.08296: -70% on sequential planning, a single agent best on SWE-bench
Verified). Keep teams to 2-4 workers, and write each part as a brief: objective, exact output, boundaries.

## Run options (per blueprint)

Each blueprint keeps its own options (`blueprints.options`, JSON; the editor's **Team settings** tab; `blueprint.create(..., options=...)` from the chat). A key left out follows config.yaml `blueprint:`.

| Option | Values | What it does |
|---|---|---|
| `mode` | `pipeline` (default), `lead` | the drawn order, or a lead (below) |
| `on_fail` | `skip` (default), `stop` | a failed worker skips only what depends on it, or ends the team |
| `parallel` | 1 (default) to 8 (`MAX_PARALLEL`); the page offers 1, 2, 4 and 8 | ready nodes side by side, in waves; each lane after the first is a harness and session of its own (`sessions` in the result) working in the first session's `team/` folder. A leader's team takes lanes nobody is on, so all together are never more than `parallel`. A block uses the lanes its team leaves free, up to its own `parallel`. See *More at once than the model has slots* |
| `board` | true (default), false | those side by side share a live board of notes, and are stopped once from writing over each other's files (*The team board*) |
| `check` | true (default), false | the check after the drawn order (not in lead mode, where the lead judges) |
| `loop` | `{"from": reviewer, "to": start, "passes": 2-10 (3)}` | when `from` is done and does not pass the work, everything from `to` to `from` works again on its review, up to `passes` times in all (*More than one pass*); not in lead mode |
| `lead_persona`, `lead_rounds` | an assistant; 1-6 (3) | who leads; how many rounds of work it may give out |

**Each one's time** (`_Run.share`, `_ahead`). The team has `blueprint.timeout_minutes` in all. When an assistant starts it is told to be
done by its share of what is left: its `weight` (1 unless set, 0.25 to 8) against all the work still ahead, at least a quarter
(`SHARE_FLOOR`) and a minute, with 30 s kept back. Work done side by side counts once: `_ahead` plays the remaining waves through
and adds up the heaviest of each, so a plan, four parts at once and a finisher get a third each, and eight parts four at a time
count as two waves. Until 2026-12-22 every assistant counted as a turn of its own, and four parts at once were each told to be
done in about a fifth of the time while the finisher got over half. A team that works one at a time gets what it always got.

**Lead nodes** (`teams`, `_Run.lead_node`). Any assistant node can be marked **leads the nodes wired into it** (the
inspector's checkbox; `{"title": "Director", "team": ["Art", "Code"]}` from the chat). The nodes wired into it are its
team: they do not run on their own in the drawn order but wait until the lead gives them a brief. When the lead's turn
comes it runs the lead loop below over its team, as its own assistant, with its own part, a brief from a lead above it
if it has one, and what the nodes wired into its team produced; its done answer goes on to the nodes after it. Team
members keep their own inputs (a node wired into a member is run before the lead, as usual, and the member sees its
answer). A lead may be on another lead's team. A check that faults a team member redoes its lead. Refused at save: a lead
with nothing wired into it, a node wired into two leads, a block as a lead, and lead nodes in a blueprint in lead mode
(that already has one lead over everyone).

**More than one pass** (`options["loop"]`, `_Run.looped`). A wire cannot go back (`order` refuses a cycle), so a loop is an option
that names two nodes: `from`, whose answer is the review, and `to`, which must be upstream of it (`_norm_loop`; a team member of a
leader is refused: loop from or to the leader). The nodes on a path between them, both included, are the loop (`self.again`; a leader brings
its team); those downstream of the loop's start but not on it wait until it is over (`self.after`).

1. The drawn order runs up to `from`. Its prompt ends with `LOOP_ASK`: list what to fix, then end with `VERDICT: PASS` or
   `VERDICT: AGAIN`. A block gets this in its request, for whoever gives its final answer. With several verdicts one AGAIN is enough
   (`_loop_verdict`); a review with none is asked for one in a short extra turn, and no clear answer counts as AGAIN.
2. On AGAIN, with passes left and at least `PASS_MIN` (120 s) for each step of another pass, the loop's nodes run again. `pass_note` tells each: the pass, the
   whole review (up to the context cap; every review is also in the team folder's `REVIEWS.md`), its own last answer, and to improve what is there
   rather than start over. The starting node is asked for a short list for each of the others by name; the reviewer first goes through its
   last review point by point.
3. On PASS, after the last pass, or when time is short, what waits downstream runs once. The answer ends
   `[Review by <node>] passed on pass 2 of at most 3`, or `not passed after 3 passes; the review says what is left`; the result has
   `loop: {passes, of, verdict}`, and each step in the log has its `pass`.

The review takes the place of the end check, which does not run. A pass that fails or is stopped ends the run with the answers of
the pass before (files changed so far stay changed: there is no roll-back). Each pass has its own part of the time (`_later`), so the first cannot
use it all; what a pass leaves over goes to the next ones. A block's part is as long as its own waves are (`_block_length`), and its workers share
that part instead of all the time that is left.

**Lead mode** (`_Run.lead`). The blueprint's nodes are the lead's team; the wires are shown to it only as a suggested
order. Each round the lead (a turn of the team's session, `_lead_prompt`) sees the request, its team with their parts,
what was done so far and the team folder, and answers with JSON: `{"assign": [{"worker", "brief"}]}` (at most 4, or `parallel` if that is more, done
side by side when `parallel` is over 1, so only independent work goes in one round) or `{"done": true, "answer"}`. Each worker
gets its part plus the lead's brief. An answer with no JSON is asked for once more; an unknown worker is named back to the
lead; on its last round it is told to say done. The lead's done answer is the run's answer.

**More at once than the model has slots.** A model server answers a fixed number of requests at once (its slots; Strata's
`--parallel`). With `parallel` above that, every assistant is at work, but the model answers them in turns: the others'
requests wait in the server's line. So more assistants than slots mostly wait, and are not expected to finish sooner. The
page says so when it applies (`/api/blueprint/limits` reports the server's `slots`). A waiting request hears nothing, and the
client used to give up after 30 s of silence (plus time for the prompt), ask again from the back of the line, and fail the
worker on the third try. `OpenAICompat` now asks the server's `/slots` when that limit passes: while every slot is busy the
wait goes on (up to `QUEUE_WAIT_MAX`, 15 minutes; Stop still ends it), and with a slot free the silence is a stuck server, given up
on as before. A server that has no `/slots` (LM Studio, hosted ones) keeps the old limit. Measured by
`evals/bench/blueprint_parallel.py` (below).

What it costs: a lead turn before and after every round, so a two-worker job is at least four turns, against two for the
pipeline (three with the check). Measured in `evals/bench/blueprint.py --stage arms` (single assistant, the old pipeline,
check, parallel, lead on the same cases).

## Composing from the chat

The assistant composes blueprints too, with the `blueprint` worker tool ([jevh/tools/blueprint.py](../../jevh/tools/blueprint.py);
the `blueprint-teams` skill, [skills/blueprint-teams/SKILL.md](../../skills/blueprint-teams/SKILL.md), teaches it when). Ask in the
chat — "create a tower defense game called God Tower, hand-painted style, campaign about non-believers trying to take down the
holy tower" — and the worker casts the team from `personas()` (the assistants and what each is for), writes the part each plays
into its description (carrying your words in: the worker only sees the request, its own description, and what the nodes wired
into it produced), wires the order, and saves with `create()`. Composing happens **only by request**: a worker never creates
a team on its own initiative — if a project looks like it would benefit from one, the worker suggests a team and waits for the
user's go-ahead (the rule stands until further notice; it is in the skill and the tool's guide too). It can also `show`,
`update`, `list`, `runs` and `delete` what is saved — "ask the worker to edit the blueprint" is `blueprint.update`. A worker may
carry a `model` pin (the same `{provider, model, ...}` block a drawn node takes) so its turns run on a chosen model;
`show()` reads it back, and updating other fields preserves it. The harness points every worker REPL at the workspace's
store (`blueprint.worker_env`: `JEVH_BLUEPRINT_DB`), so what a worker saves is what the page shows (its `rev` poll picks it up)
and what you save is what the worker sees. Running stays the user's: the page's Run button or the command line below — a
composed team is a draft until you submit it, and you can edit any node on the page first.

## The page

The rail's blueprint icon opens **Blueprints**. With none saved it offers four starts (empty, *Research and write*, *Plan,
build, test*, *Team with a leader*: `BP_TPL`); **New blueprint** offers the same. Each card shows the team in the order it
works, how many may work at once, how the last run went, and **Run** (or **Stop**), **Edit**, **Results**, **Activity**;
**More** holds *Use as a step in other teams* (a block) and *Delete*.

The editor works on a copy (`BP.draft`). The page is refreshed whenever any blueprint changes or runs, and a refresh only
repaints what shows the run (`bpSync`, `bpPaintRun`), never the drawing. Before 2026-12-21 it redrew the editor from the store:
starting a run threw unsaved assistants away and ran the older drawing. Now **Run** saves first when there are unsaved changes,
leaving with unsaved changes asks, and a blueprint changed elsewhere meanwhile is said, with the choice of which to keep.

- **+ Assistant**, **+ Saved team** (a block) and **Tidy up** (lines them up by step). A number on each one is the step it
  works in (`bpDepths`); the same number means they can work at the same time.
- Connect by dragging from the right dot to the next assistant, by clicking the dot and then the assistant, or by ticking
  **Works after** in the panel (keyboard and phone). Click a line to remove it. A loop is refused with the names.
- The panel has two tabs: **Assistant** (name, who does it, what it should do, works after, leader) and **Team settings**
  (the run options above).
- While a team works, a bar says who is working and how many are done, each assistant's box says *Working*, *Finished* or
  *Failed*, and **Stop** is beside **Save**. A page opened mid-run catches up from `/api/blueprint/activity` (`steps`). When it
  is done, its result opens under the drawing: the answer, then each assistant's own.
- Errors are said in the page, with the assistants' names. Nothing in the editor needs a mouse.

## The command line

```
paragon blueprint                                # the blueprints (list is the default)
paragon blueprint show 3                         # a blueprint's nodes and wires
paragon blueprint run 3 "ship the landing page"  # run it here, in this terminal
paragon blueprint runs 3                         # a blueprint's last runs
paragon blueprint block 3 [--off]                # mark it as / no longer a reusable block
paragon blueprint rm 3                           # remove it
```

## Settings (config.yaml `blueprint:`)

| Key | Default | What it does |
|---|---|---|
| `timeout_minutes` | 60 | a run stopped after this long |
| `keep_runs` | 30 | runs kept per blueprint |
| `max_blueprints` | 60 | blueprints kept |
| `max_nodes` | 30 | nodes in one blueprint |
| `answer_cap` | 6000 | characters of a run's final answer kept (and of each node's answer in the run's log) |
| `context_cap` | 8000 | characters of what the nodes wired into a node produced, shown to it in total: short answers whole, the room left split evenly among long ones, and a cut answer says so |

## Checking it

**More than one pass, measured** (2026-12-22, `evals/bench/blueprint_loop.py`, Qwen4 35B A3B Q8 on Strata; every run starts from the same given
first pass). From faulty work the loop ended with every check right in 5 of 5 runs (60/60), in 2 or 3 passes; the check with one redo in none
(43/60), since it sends one assistant back and both had faults. Time: 283 s against 262 s, held-out 222 s against 352 s. From work that was
already right nothing broke, and 3 of 5 runs stopped after the first pass; the other two went on for a second and a third pass that was not needed
(the held-out one took 408 s). No review said "passed" over work the checks fail. Small code tasks only: a long build is not measured.

**Shares of the time, measured** (2026-12-22, `evals/bench/blueprint_shares.py`, 240 s teams, 4 + 2 runs an arm). New against old: 171/172 checks
right against 166/172, the joined file right in 5/6 against 4/6, tests and notes complete 17/44 against 9/44 (all of that gain on the main team; 6 and
7 of 12 on the held-out one). The cost: the one who joins the parts ran into its time in 4 of 6 runs against none, and a run took longer (155 s against 91 s, held-out 169 s
against 146 s). Give the last one a larger `weight` when it has much to do.

**Several at once, measured** (2026-12-21, `evals/bench/blueprint_parallel.py`, Qwen4 35B A3B Q8 on Strata with 4 slots; the check
off, one short file per assistant).

| | Result |
|---|---|
| Requests waiting while all 4 slots were busy, old client | 0 of 8 answered: every one given up at 30 s |
| The same, new client | 8 of 8 answered, longest wait 54 s |
| Team of 8, `parallel` 1 | 2/2 right, median 95 s |
| Team of 8, `parallel` 4 | 2/2 right, 4 at work at once, median 89 s |
| Team of 8, `parallel` 8 | 2/2 right, 8 at work at once (4 slots busy), median 114 s (95 and 132) |
| Held out: 6 plus one that joins them, `parallel` 4 and 8 | 1/1 right each, 4 and 6 at work at once, 90 s each |

So 4 and 8 are honoured and nothing is lost in line, but on this server more at once was hardly faster (4) or slower (8): the slots
share the same graphics cards. These are two runs each (one held out) of small jobs: too few to rank the times, and long
builds were not measured. That is why the default stays 1. A `parallel` 8 team with failed files or "nothing streamed" would mean the
waiting is wrong.

**The team board, measured** (2026-12-21, `evals/bench/team_board.py`, Qwen4 35B A3B Q8 on Strata with 4 slots; small teams of 2 to 4
at once; scored by running or reading what they made).

| Cases | Board off | Board on |
|---|---|---|
| A part must use what another settles (8 runs each) | 7/8, median 68 s | 8/8, 55 s |
| Three write one page (4 each) | 0/4, 53 s | 4/4, 106 s |
| Parts with nothing in common (4 each) | 4/4, 45 s | 4/4, 49 s |
| Held out: must use what another settles (3 each) | 3/3, 133 s | 3/3, 101 s |
| Held out: two write one settings file (3 each) | 1/3, 31 s | 1/3, 40 s |
| Held out: nothing in common (3 each) | 3/3, 34 s | 3/3, 36 s |

The gain is in files several write: without the board parts of the page were lost every time. It costs about twice the time and
tokens there, and next to nothing where nobody has to agree. The held-out settings file was no better: in both failures with the
board nothing was lost, but the two agreed on key names the request did not ask for (`screen_width`, or groups in a file asked to
be flat). So the board keeps work and makes parts agree; it does not make them follow the request more closely. Few runs of small
jobs: long builds, leaders and more than four at once were not measured.

`tests/test_blueprint.py` (offline: the graph is checked, a run is a team in one session with each worker a pinned turn, blocks
run recursively, the queue serializes and stops, the API and the command line work), `tests/test_blueprint_tool.py` (the worker's
tool: the cast, composing and editing, the refusals, the store the harness gives worker REPLs, the skill),
`tests/test_team_board.py` (the board: notes reach the others in time, the same file, `final()` held once, a leader beside others) and
`tests/test_blueprint_ui.py` (the page in a real browser: draw, connect, run, read, reuse, delete; unsaved work survives a refresh; 4 and 8; phone and dark). Live models: `python evals/bench/blueprint.py` (`--stage compose|run|arms`,
`--repeat`, `--holdout`, `--offline`): the worker composes a team only when asked (and never runs it), and real teams hand a
file on, merge two branches, run a block and stop. Run 2026-12-18 on Qwen4-35B-A3B (Strata, `jev.mode: none`, 2 repeats): composing FIRE 6/6 (a lead team included), HOLD 6/6
(held-out FIRE 2/2, HOLD 4/4); teams at work 9/9 plus a lead node briefing two workers 2/2; the arms stage 50/50 in every arm,
so these cases are too easy to show a team beating one assistant (one assistant 10 s, the old pipeline 16 s, check 21-28 s,
side by side 20-27 s, lead 31-37 s median). The check asked for no redo and missed nothing. Side by side gave no speed-up on
two slots of one GPU.


## Watching a team work

While a team runs, every worker's steps stream to the page (`blueprint_activity` events; `run_blueprint(...,
on_activity=)`): when it starts, what it says, each piece of code it runs (in words, with the code a click away), the
output and errors, the questions it asked (answered by nobody, or by the standing answers), and its answer. Each line
is put under the node whose turn it is (the check and a lead's rounds included). On the list, a running card shows its
newest line and a **Watch** button opens the whole feed; in the editor the **Activity** panel under the canvas shows the
whole team, or only the worker you click. The hub keeps the last 400 lines of each blueprint's latest run
(`GET /api/blueprint/activity?id=`), so a page opened mid-run catches up; a dashboard restart forgets them (the run's
session in History keeps everything).

Every worker, a team's included, is also pointed at the harness's ideas file (`ctx['folders']['ideas']`, config
`ideas_file`, default `workspace/feature-ideas.md`) and told it may add a dated line when something in the harness was
missing, slow or in the way.
