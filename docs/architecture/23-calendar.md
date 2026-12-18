# 23. Calendar: tasks done on a day

The dashboard's **Calendar** page is a month view of tasks the assistant does on a day: click a day, add a task ("tomorrow at 8:30,
summarize my unread mail"; "on the 20th, book the flight"), and the dashboard starts each one when its time comes, as a turn of its
own, and keeps what it did. You can also put tasks on the calendar yourself: `paragon calendar`, or an assistant's own `calendar`
tool ("renew the domain on the 22nd"). This page is what happens between the day and the answer. Source:
[jevh/calendar.py](../../jevh/calendar.py). Function names are given instead of line numbers: search for them.

**Status: benched live 2026-12-18** (Qwen4-35B-A3B on Strata, `jev.mode: none`, `evals/bench/calendar.py`, 2 repeats): tasks,
Stop, the time limit and the timer 12/12, and 10/10 again with the reworded cases (held-out tasks 6/6); the chat's calendar tool never put a task on the calendar
unasked (HOLD 6/6) and put the asked ones on the right day 5/8 (FIRE: "in 3 days" twice got 9:00 instead of all day; "next
Friday", said on a Friday, once put nothing on). Read those misses before trusting a phrase like that. The old Cron page is gone: its jobs
(`workspace/cron.db`) come over once, as repeating tasks, the first time the dashboard opens `workspace/calendar.db`.

```mermaid
flowchart LR
  PAGE["Calendar page<br/>index.html: renderCalendar, calOpenDialog"] -->|"POST /api/calendar/add, update, run, stop, delete"| API["web/server.py<br/>calendar_* routes"]
  CLI["paragon calendar<br/>calendar.main"] --> STORE
  TOOL["calendar tool<br/>tools/calendar.py"] --> STORE
  API --> STORE[("workspace/calendar.db<br/>events, runs")]
  TIMER["Runner.once<br/>every calendar.tick seconds"] -->|"due / claim"| STORE
  TIMER -->|"queue (one at a time)"| WORK["Runner._work"]
  WORK -->|"Hub._run_calendar_event"| RJ["calendar.run_event"]
  RJ -->|"Hub._factory(on_event): a new session"| H["Harness.turn(prompt)"]
  H -->|"question event"| RJ
  RJ -->|"Harness.answer: nobody is here"| H
  WORK -->|"finish_run: status, answer, session"| STORE
  WORK -->|"publish calendar, calendar_done"| PAGE
  PAGE -->|"Open in chat: /api/history/session/load"| HIST["History: the run's session"]
```

## The day, the time, the repeat

A task has a **day** (`date`, YYYY-MM-DD), an optional **time** (`time`, HH:MM) and an optional **repeat** (a five-field cron
expression in local time). `parse_day` reads the day the way you say it: `today`, `tomorrow`, `2026-12-20`, `dec 20`, `friday`,
`next friday`, `in 3 days`. (`friday` said on a Friday is today; `next friday` said on a Friday is a week from today. The chat's `calendar.add` returns `human` and `read_back`, the day it chose in words, and its guide tells the worker to pass it on and fix a wrong pick; it also tells the worker never to invent a time for "in 3 days".) A task with no time is **all day**: due at 9 in the morning (`ALL_DAY_HOUR`), and it has until the end
of its day to run. A repeat is stored as a cron expression and read the way the Cron page read it: `from_text` also reads phrases
(`daily`, `weekdays at 8:30`, `every monday and wednesday at 9`, `monthly on the 1st at noon`, `30 8 * * 1-5`, `@daily`);
`CronExpr.next_after` finds the next minute it allows; `describe` puts it back in words. `check_repeat` refuses what never runs
(February 30) and what repeats faster than `calendar.min_minutes`, with a sentence the page shows as typed
(`POST /api/calendar/check`, called while the dialog is open; `next_due` is what `add` and `update` use, and what the check returns).

After a run, a repeating task moves to its next time (`Runner.once` -> `Calendar.advance`); a one-off is **done**. You can mark a
one-off done yourself, or put a done task back (`undone`); `pause`/`resume` keep any task from running (`off`).

## What is stored

`workspace/calendar.db` (SQLite, WAL, shared by every process on the workspace):

| Table | Columns | Notes |
|---|---|---|
| `events` | `id, name, prompt, persona, date, time, recur, status, due, created` | one per task; `status` is `scheduled`, `off`, `running`, `done` or `failed`; `due` is the timestamp the runner watches (NULL when it should not run) |
| `runs` | `id, event_id, trigger, due, started, finished, status, session, answer, error, seconds, beat` | one per run; `trigger` is `schedule` or `manual`; `beat` marks a run alive (see "Missed") |

`Calendar.add` / `update` / `delete` are the only writers of `events` besides the runner; `migrate_from_cron` copies the old
`workspace/cron.db` jobs over once (a paused job stays `off`; its past runs are left behind, the runs table starts fresh).

## The runner

`Runner` starts the tasks whose time has come, every `calendar.tick` seconds, on a thread of its own:

- **Due.** `Calendar.due(now)` lists `scheduled` tasks whose `due` has passed.
- **Deferred.** A run waits while one of yours is running (`Hub.busy`). A task that is due mid-turn is left alone and tried again
  at the next tick, until it is `calendar.grace_minutes` late.
- **Missed, not made up.** A task later than that (the dashboard was off, or you were busy all that time) gets one `missed` run and
  moves on. A one-off whose day has passed is missed and done with; a repeating task jumps to its next time. A task due every
  morning that finds the dashboard off at 8:30 should not run at noon.
- **Claimed.** `Calendar.claim` moves `due` on with `UPDATE ... WHERE due = <what was read>`: of two dashboards on one workspace
  (the phone dashboard and the app hub are both running here), only the one whose update changed a row starts the run.
- **Skipped.** A task whose previous run is still going is recorded `skipped` for that time.
- **One at a time.** Started tasks go in a queue and a single worker thread runs them in order: a local model serves one task well,
  not several.

`run_now` (the Run now button) queues a run by hand and leaves the day and the repeat alone. `stop_run` sets the run's Stop event.

Each tick also refreshes a `beat` on this process's runs, and `reap` ends as `interrupted` any run whose beat is older than three
minutes: the dashboard that owned it was closed or crashed. With no dashboard running nothing starts; `paragon calendar run <id>`
runs one task by hand.

## One run

`run_event` builds a **new Harness** with `Hub._factory`, so a run has a session of its own: it neither reads nor disturbs the chat,
appears in History, and is reviewable like any session. It sees what any new session sees (memory, skills, its assistant's tools),
plus the user's devices. Then `Harness.turn(prompt, force=persona)`.

Nobody is there to answer: a `question` event from the worker is answered at once with "nobody is here to answer: use your best
judgement, or finish and say what you need" (`NOBODY`). Stop sets an event a watcher thread turns into `Harness.cancel`; a timer
does the same after `calendar.timeout_minutes` and marks the run an error. `run_event` never raises: a harness that cannot be
built, or a turn that crashes, is an `error` run.

Events (`calendar`, `calendar_done`) go to the page, which shows a toast and a count on the rail button for runs you have not
looked at.

## What this does not do

- It does not run while the dashboard is off, and does not catch up after (a missed one-off is marked, not made up).
- It does not notify you outside the dashboard (no push, no e-mail).
- Tasks are created on the page, with `paragon calendar`, or by an assistant with the `calendar` tool; the tool is how "tomorrow,
  ..." turns in the chat become tasks.
- A task's tools run unattended: an assistant with the `desktop` or `devices` tool can act on your computers with nobody watching.
  Pin a task to a conservative assistant, and read its first runs.

## Checking it

| What | How |
|---|---|
| Days, repeats, store, runner decisions, the cron migration, a real harness with scripted models, the API, the CLI | `python -m pytest tests/test_calendar.py -q` |
| The page in a real browser | `python -m pytest tests/test_calendar_ui.py -q` |
| Live models | `python evals/bench/calendar.py` (`--repeat`, `--holdout`, `--stage tasks\|timer\|tool`, `--offline`): `tool` is chat turns that should, or must not, put a task on the calendar |

The bench's thresholds are guesses until it has been run and read; it says which result would mean the feature is wrong.
