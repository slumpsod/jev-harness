# 10 · Control and observability

## The event bus

Every part of the harness reports what it does through one callback, `on_event(kind, data)`. It
sends each event to the UI callback, wrapped by `_shielded` (`orchestrator.py:86`) so a bug in a
display handler can never stop the work, and then to the failure watch, which logs what went wrong
(`emit`, `orchestrator.py:190`; [11](11-failure-log.md)). Worker events go through `Worker.on_step` → `Harness._on_worker` (`orchestrator.py:605`),
which adds `task_id` and turns `tool_usage` into a usage row instead of an event.

```mermaid
flowchart LR
  subgraph Sources
    H["Harness<br/>route, skills, memory, collab, tools, tier,<br/>start, request, done, unwaited, swap,<br/>jev_error, question, answered, cancel,<br/>thinking_watch, review, progress,<br/>interject, aside, queued"]
    W["Worker.on_step<br/>code, output, context, compact,<br/>progress_check, verify, escalate, tool_usage,<br/>steer, redirect"]
    L["Learner<br/>learned, learn_error"]
  end
  W --> OW["Harness._on_worker<br/>+ task_id"]
  OW -- "tool_usage" --> U[("usage.db<br/>kind jev_tools")]
  OW --> EM["emit(kind, data)"]
  H --> EM
  L --> EM
  EM --> SH["_shielded UI callback"]
  EM --> FW["FailureWatch<br/>→ failures.db, hooks"]
  FW -- "failure, hook_error" --> SH
  SH -- "CLI" --> PR["Printer<br/>cli.py:60"]
  SH -- "dashboard" --> HUB["Hub.publish<br/>seq, ts, kind, turn, data<br/>last MAX_EVENTS kept"]
  HUB --> SSE["GET /api/events (SSE)<br/>backlog since seq, then live"]
  SSE --> UI["Inspector (timeline + decisions) ·<br/>Artifacts · Status · Usage"]
```

### Event catalog

| Event | Emitted by | Data | Shown in |
|---|---|---|---|
| `turn_start` / `turn_done` / `turn_error` | `Hub.start_turn` (`web/server.py:99`) | turn record (answer, tasks, trace, usage) | chat, Inspector (timeline) |
| `route` | `_turn` | `RouteDecision` (probabilities, continues, replies, follows, reason) | Inspector, CLI |
| `skills` | `run_task` | `SkillDecision` (probs, none, fits, picked) | Inspector |
| `memory` | `run_task` | `MemoryDecision` (kept, scores) + candidate count | Inspector |
| `collab` | `run_task` | `CollabDecision` (suggested, scores, complexity) | Inspector |
| `tools` | `run_task` | `ToolDecision` (tools, scores, mcp, mcp_probs, mcp_fits) | Inspector |
| `tier` | `run_task` | `TierDecision` (tier, p_strong, reason) | Inspector: timeline colour |
| `start` / `done` | `run_task` | task (+ model) / task + `WorkerResult` | Inspector: timeline lanes |
| `request` | `_start_request` | sub-task, approved, scores or reason | Inspector: timeline hand-offs |
| `unwaited` | `run_task` | a hand-off's result the parent never waited for | Inspector: timeline |
| `code` / `output` | Worker | step, code / output, error | chat (verbose), CLI `/verbose` |
| `context` | `_report_context` | estimated tokens by part, limit, and the model's window when known (`window`, `source`, `loaded`, `max`, `parallel`, `warn`) | context ring and its popover, CLI (a warning when the window is too small) |
| `compact` | `_compact` | tokens before/after, full, notes, dropped | Inspector: timeline, CLI |
| `progress_check` | `_stalled` | circles, stuck, strike, new_pages | Inspector, CLI |
| `thinking_watch` | `_watch_fn` | p (testable), search, chars | Inspector |
| `progress` | LLM `on_progress` | persona, chunks, thinking, tps | live token counts and speed: every 50 chunks, with `tps` the speed of those last 50; once more with `tps` 0 when a call that reported any ends |
| `verify` | `_bounce` | ok, problems, checks, scores, bounced | Inspector, CLI |
| `review` | `_verify_fn` | persona, tier of the reviewer | Inspector |
| `escalate` | `_bounce` | the strong model swapped in | Inspector: timeline, CLI |
| `swap` | LM Studio gate | unloaded, loaded, seconds | Inspector: timeline markers, Status |
| `question` / `answered` / `question_timeout` | `_ask_user` | question id, options, `secret` / answer (`(hidden)` for a secret) | chat buttons; a secret question has a hidden input |
| `cancel` | `Harness.cancel` | number of workers | chat |
| `jev_error` | `_safe` | step, error | CLI, Inspector |
| `learned` / `learn_error` | Learner | facts, retired, skill, scores / error | Memory tab, CLI |
| `failure` | FailureWatch | id, source, kind, summary, persona, task | CLI, Failures view |
| `hook_error` | FailureWatch | hook, event, error (a broken hook, not a task failure) | CLI |
| `interject` | `Harness.interject` | text, kind, outcome (corrected / status / queued / stopped), replaces, probs, the instant line | chat (what became of your message), CLI ([16](16-interjection.md)) |
| `aside` | `Harness._aside_async` | question, answer, source (model / state), seconds, context, tokens | chat (the quick reply), CLI |
| `history` | `Categorizer` (`history.py`) | session Jev has just sorted, or the error | the History tab refreshes ([18](18-session-history.md)) |
| `steer` / `redirect` | Worker via `_on_worker` | step, text, replaces / chars kept of the cut reply | chat activity, CLI |
| `queued` | `Harness` | texts, queue, late | the queue above the message box, CLI |
| `review_flag` / `review_start` / `review_done` / `review_error` | Hub (session review) | flag id, session, review | Review view |
| `review_flag` / `review_start` / `review_done` / `review_error` | dashboard review API (`web/server.py`) | flag id and session; verdict / error | Review tab |

## Stop: one flag reaches everything

```mermaid
sequenceDiagram
  participant UI as Stop button / Ctrl-C
  participant H as Harness.cancel
  participant LC as LLM callers (OpenAICompat._chat)
  participant R as every running REPL
  participant Q as pending ask_user waits
  participant W as workers
  UI->>H: POST /api/cancel or KeyboardInterrupt
  H->>H: _cancel.set(), event cancel
  LC->>LC: sees the flag within 0.1s → stops waiting for the reader thread and hangs up<br/>(LM Studio stops generating, even while it is still reading the prompt)
  H->>R: close(kill=True): kill process tree (Chromium, jobs)
  H->>Q: event.set() on each waiting question
  W->>W: next _check() raises Cancelled
  Note over H: new hand-offs refused. The root is recorded as cancelled,<br/>memory gets the message + STOPPED_NOTE, checkpoint offered for resume
```

## ask_user: a worker waits for the user

`ask_user(question, options)` in the REPL → callback → `Harness._ask_user`
(`orchestrator.py:362`). This registers a `PendingQuestion` (up to 8 options), emits `question`,
and waits in 0.5s ticks for `answer()` (dashboard `/api/answer`, or the CLI prompt), up to
`limits.ask_timeout` (30 min). On timeout the worker gets "(no answer from the user … continue
with your best judgement)". Its REPL (variables, an open browser page) stays alive the whole time.

## Usage tracking (`usage.py`)

```mermaid
flowchart LR
  A["Metered.chat<br/>worker / reviewer / learning calls"] -- "llm / learn" --> R["Harness._record<br/>+ _where(): session, turn,<br/>task, persona"]
  B["Jev.on_call<br/>every harness Jev call"] -- "jev" --> R
  C["ExecResult.usage<br/>tools' own Jev calls"] -- "jev_tools" --> R
  D["gate.on_swap"] -- "swap" --> R
  R --> DB[("usage.db<br/>ts, session, turn, task, persona, kind,<br/>model, tier, calls, input, output,<br/>thinking, seconds, cost")]
  DB --> S1["TurnResult.usage → footer line<br/>'12.1k in / 597 out (308 thinking) · model 24s · 66 tok/s · Jev 19.0s, 33 calls'"]
  DB --> S2["CLI /usage: session, 24h, 7d"]
  DB --> S3["dashboard /api/usage: by kind, model, persona, per turn"]
```

Cost is computed only for models priced under `prices:` in config.

**Tokens per second** (`decode_seconds` per call): the time the model spent writing, the prompt's reading left out, so a long
context does not drag the number down. It is llama.cpp's own `timings.predicted_ms` when the server sends it (it counts
speculative decoding correctly), else the span between the first and the last streamed token, and only for a reply that
streamed token by token. A model that reports neither (a hosted one, or a server that holds the reply back) has no rate, and the
footer then shows none. The rate is the output of the calls with a known decode time over that time, so it never mixes in another
model's tokens; with hand-offs running in parallel it is the average per stream, not the sum.

## Where to watch each part live

| Part | Watch it in |
|---|---|
| Routing, skills, memory, tools, tier, collaborators, approvals | dashboard **Inspector** (select a turn), under its timeline; CLI `/trace` shows raw Jev answers |
| Every task and hand-off over time | dashboard **Inspector**'s timeline (one lane per task, tier colours, swap markers; a lane's name jumps to that task's decisions) |
| How fast the model is writing now | the tokens-per-second figure beside the context ring under the message box (one stream: its rate; parallel hand-offs: the sum; hidden between calls and for replies under 50 tokens), the rate after a task's name in the Inspector's timeline, and the CLI's `generating:` line |
| A step's thinking as it streams | `…/task folder/thinking/step-NN.txt`, dashboard `/api/thinking` |
| Code and output per step | CLI `/verbose`; `code` / `output` events; dashboard: the chips under an answer open to one line per step, and a step opens to its code and output |
| Context size and compaction | context ring under the message box (`context` event); `compact` events; `paragon context` for what each model's window is |
| Stalls, pauses, gate bounces | `progress_check`, `thinking_watch`, `verify`, `escalate` events |
| The browser tool | "Watch browser": a window, or docked in the dashboard's Browser panel (CDP mirror, `/api/browser/frame`, `/api/browser/input`) |
| LM Studio, Jev adapter, semif, ComfyUI, GPU | dashboard **Status** (`/api/status`); CLI `/jev` |
| Deliverables | dashboard **Artifacts** (`/api/artifacts`, `/api/file`: HTML in a CSP sandbox) |
| Failures | CLI `/failures`; dashboard Failures view (`/api/failures`); `python -m jevh.failures` |
| Flagged sessions and model reviews | CLI `/flag`, `/note`, `/flags`, `/review`; dashboard review (`/api/reviews…`); `python -m jevh.review` |
| Refinement attempts | `python -m jevh.refine status`, `report <id>`; `workspace/refine/<id>/` |
| Memory, facts, learned skills | dashboard **Memory** tab (`/api/memory`, `/api/skills/review`, `/api/memory/forget`); CLI `/facts`, `/forget` |
| Cost and time | footer line, CLI `/usage`, dashboard **Usage** tab |
| A task's full conversation | `…/task folder/checkpoint.json` |

## Dashboard security (`web/server.py`)

The agent runs code, so the dashboard binds to 127.0.0.1 only. It rejects foreign `Host`
headers, requires a per-launch token on every `/api` call, and refuses POSTs from other origins.
It serves files only from the workspace, with a CSP sandbox on HTML.
