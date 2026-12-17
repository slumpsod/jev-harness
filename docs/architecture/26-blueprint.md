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
with a title and a description — the part it plays) or a **block** (another saved blueprint, used as one node). A wire `a -> b`
means *b works after a, and sees what a produced*. `order` is the topological sequence a run follows: every node after the nodes
wired into it; a graph that loops back on itself is refused there, with the nodes that are stuck named. Every save also goes
through `Blueprints.save`, which checks the node ids, the wires between nodes that exist, the blocks that are saved, and — via
`_check_no_cycle` — that a blueprint cannot end up inside itself even through blocks.

## What is stored

`workspace/blueprint.db` (SQLite, WAL, shared by every process on the workspace):

| Table | Holds |
|---|---|
| `blueprints` | name, description, the graph as JSON (`nodes`, `edges`), `is_block` (may be used as a node of another blueprint), created, updated |
| `runs` | per run: the request, started and finished, `status`, the `session` the team worked in, the final answer (cut at `answer_cap`), an error, seconds, and the node log as JSON: per node its id, title, `status`, answer, error, seconds — and for a block node, its sub-run's log |
| `meta` | `rev` (goes up on every change, by any process: a page holding the last one knows nothing changed) |

A run is `queued`, then `running`, then `ok`, `error`, `cancelled` (Stop), or `interrupted` (`Blueprints.reap` ends runs whose
process died mid-run — a restart, a crash — after six hours without a finish).

## Running a team

`run_blueprint` is one team at work in **one session of its own** (History lists it; the page's *Open session* carries on in the
chat). For each node, in `order`: the worker gets a turn (`_node_prompt`) whose prompt says the request, its own description, and
what the nodes wired into it produced (each cut at `context_cap`). The node's persona is pinned for that turn
(`Harness.turn(force=...)`), so the team really is the assistants you placed. Nobody is there to answer a worker's questions:
`Harness.answer` answers as cron does ("use your best judgment"). A node that errors does not stop the team: the nodes after it
see the error as its output and decide for themselves; the run's status is `error` when any node failed. A **block** node runs
the blueprint it points at recursively, in the team's session (`depth < 4`), and hands its answer on like any other node. The
whole team is measured against `blueprint.timeout_minutes` from its own start; Stop cancels every node left, and they are
logged as cancelled. `Runner` runs one blueprint at a time on a thread of its own (local models serve one team well, not
several); queued runs wait their turn, and `stop_run` ends the running one.

## Composing from the chat

The assistant composes blueprints too, with the `blueprint` worker tool ([jevh/tools/blueprint.py](../../jevh/tools/blueprint.py);
the `blueprint-teams` skill, [skills/blueprint-teams/SKILL.md](../../skills/blueprint-teams/SKILL.md), teaches it when). Ask in the
chat — "create a tower defense game called God Tower, hand-painted style, campaign about non-believers trying to take down the
holy tower" — and the worker casts the team from `personas()` (the assistants and what each is for), writes the part each plays
into its description (carrying your words in: the worker only sees the request, its own description, and what the nodes wired
into it produced), wires the order, and saves with `create()`. Composing happens **only by request**: a worker never creates
a team on its own initiative — if a project looks like it would benefit from one, the worker suggests a team and waits for the
user's go-ahead (the rule stands until further notice; it is in the skill and the tool's guide too). It can also `show`,
`update`, `list`, `runs` and `delete` what is saved — "ask the worker to edit the blueprint" is `blueprint.update`. The harness points every worker REPL at the workspace's
store (`blueprint.worker_env`: `JEVH_BLUEPRINT_DB`), so what a worker saves is what the page shows (its `rev` poll picks it up)
and what you save is what the worker sees. Running stays the user's: the page's Run button or the command line below — a
composed team is a draft until you submit it, and you can edit any node on the page first.

## The page

The rail's blueprint icon opens the page. **New blueprint** opens a dialog (name, what the team is for) and goes straight into
the editor. The editor is a canvas: **+ Assistant** and **+ Block** place nodes, drag to place them, click a node to select it —
the inspector on the right sets its title, assistant, block and description — and click a node's right dot, then another node,
to wire the order (click a wire to remove it). **Save** keeps the graph; **Run** asks for the request and starts the team. The
list of blueprints shows each one's nodes and wires, whether it is a block, its last run, and its runs: each run's status, the
answer, and *Open session*. **Save as block** / **Un-block** toggles whether other blueprints may use it as a node; a blueprint
in use as a block cannot be deleted until those wires are removed. While a team works, each node's dot shows its state live
(`blueprint_step` events), and a toast says when the team is done.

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
| `answer_cap` | 2000 | characters of a run's final answer kept |
| `context_cap` | 8000 | characters of what a node produced shown to the nodes after it |

## Checking it

`tests/test_blueprint.py` (offline: the graph is checked, a run is a team in one session with each worker a pinned turn, blocks
run recursively, the queue serializes and stops, the API and the command line work), `tests/test_blueprint_tool.py` (the worker's
tool: the cast, composing and editing, the refusals, the store the harness gives worker REPLs, the skill) and
`tests/test_blueprint_ui.py` (the page in a real browser: draw, wire, run, read, block, delete). Live models: not yet benched — the honest check is drawing a two-node
team and running it with a request you can verify by hand.
