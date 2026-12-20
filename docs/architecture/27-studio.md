# 27. The studio: big jobs as a search, not a single pass

**Status: being built, not verified live.** This page is the design. Each part says what exists and what doesn't. Why it exists, and what it must beat, is in the 2026-12-19 blind results: the owner team against one assistant is 3–3 over 6 pairs, 28% of builds can't be played or finished, and scores spread from 2 to 9.

A Blueprint team ([26](26-blueprint.md)) runs once: workers in a fixed shape, about 45 minutes, one result. The studio is for jobs worth hours: a game, a website, a film, a hard problem. It treats the job as a search with measurement:

```mermaid
flowchart LR
  BRIEF["1. Brief<br/>your words + a few questions"] --> DONE["2. Definition of done<br/>checkers + critic rubric<br/>(you approve)"]
  DONE --> KIT["3. Kit<br/>the closest tested base<br/>(or build one first)"]
  KIT --> SEARCH["4. Search<br/>concepts → builds → tuning → merge"]
  SEARCH -->|"every candidate"| MEASURE["checkers (pass/fail)<br/>critic (better/worse)"]
  MEASURE --> SEARCH
  SEARCH --> DELIVER["5. Delivery<br/>finalists side by side, you pick"]
  DELIVER --> MEMORY[("studio memory<br/>what won, what lost, your picks")]
  MEMORY --> DONE
  MEMORY --> SEARCH
  CAL["Calendar<br/>booked GPU time"] -.->|"runs only inside its booking"| SEARCH
```

## The five parts of a job

| Part | What it is | Where it lives |
|---|---|---|
| **Kit** | a tested base, so the model only writes what makes this job this job | `kits/<kind>/`: games first (`kits/side/`), then Pantheon's library for sites and films, then an app kit |
| **Checkers** | "is it right?": pass or fail, plus numbers, with no model involved | the game player bot (`evals/bench/playbot.py`), level checker, feel lab; Playwright flows, hidden tests |
| **Critic** | "is it good?": compares two candidates the way you would | a local vision model on screenshots and clips; tuned by your picks |
| **Search** | many tries: keep the best, mutate it, merge | `jevh/studio/` (to build) |
| **Memory** | what worked, what lost and why, and your picks, per kind of job | `workspace/studio/memory/` (to build) |

The definition of done is written before anything is built: the checkers the job must pass and the critic's rubric. You approve it in one glance. This is what makes an open request measurable.

## Rules

- **Local first.** Every model call in a studio run uses the local models. No cloud model takes part in a run. A cloud model may judge a benchmark from outside the harness.
- **It asks for its time.** A long run asks for the GPUs (how long, why, what it will stop) and books a block on the Calendar ([23](23-calendar.md)). It works only inside its booking. While you are out it can ask for more time or suggest better times, as a calendar request, and it never overruns. It stops when you need the harness, saves where it got to, and carries on in its next booking.
- **Checkers come from the harness, not from the worker.** A worker never grades itself with a script it wrote. The 2026-12-19 team passed its own playthrough by calling debug kills.
- **Each step is measured.** A change to the studio lands with a live bench comparing it with the previous version and with one assistant, and is reverted if it doesn't move its number.

## What exists

- **`kits/CONTRACT.md`:** the game contract every kit game exposes, with seven rules, each from a real bug.
- **`kits/side/`:** the side-scroller kit (Forge side kit v0.1), extracted from Sporelight (9/10).
  - It's about 3,100 lines of plain JS: engine, world, actors, a boss framework, screens and hooks.
  - Two example games show it works: Sporelight ported onto it, and Tiny Tower written only as content.
  - `kits/side/tools/release.py` makes the store page, screenshots, capsule and a checked zip.
  - `tests/test_kit_side.py` has 18 tests.
- **`evals/bench/playbot.py`:** the game checker.
  - Real keyboard and mouse input only. It reads state without assuming names, and never calls kill, god, damage or win hooks.
  - Each check gives pass, fail or unknown: boots, errors, visible, combat (including NaN entities), progress, boss.
  - The verdict is broken, playable or unverified.
  - **Calibrated on the 18 judged builds:** none of the 13 good games was called broken, and 3 of the 5 broken ones were caught. One of those was caught for the wrong reason, and the other 2 hide their state.
  - **On the kit:** the clean demo is playable, and every planted bug is caught (hit once, a boss that can't be hurt, a black screen, a thrown error, NaN enemies).
- **`evals/bench/teams.py` arms `single_kit` and `owner_kit`:** the same request, with the kit copied into the project. The open set's score now comes from the player bot.

- **`jevh/studio.py`:** the studio itself (`paragon studio new|run|status`).
  - **Attempts:** a job makes N separate attempts, each in its own folder. Each writes `DONE.md` first and is told what the earlier ones chose, so they differ.
  - **Measuring:** each attempt is measured by the harness's checker, never one the worker wrote. A kit game is played by the player bot; any other job uses its own check command.
  - **Fixing:** the best attempt gets the findings back for fix rounds. A round that measures worse is undone.
  - **Saving:** the state is saved after every step in `workspace/studio/<job>/studio.json`. The final copy is in `final/`.
- **GPU time:**
  - `new` estimates the minutes, finds the next free Calendar slot (30 minutes clear of any other task, never inside another booking), asks, and books it as a Calendar task, `/studio run <job> --minutes M`.
  - The Calendar runner hands that prompt to the studio (`calendar.run_event`), and the run stops at the end of its booking, or on Stop.
  - Work left over is booked into the next free slot. The booking shows on the Calendar, where it can be moved or removed.
  - Not yet: asking in the chat (today the question is asked in the terminal), and asking for better times while you are out.
- **`evals/bench/teams.py` arm `studio_kit`:** the studio on the side-scroller request, judged like any arm. It takes about 4 times one run's time, so it is compared with `single_kit` at the same total minutes too.
- **Tests:** `tests/test_studio.py` covers attempts, fix rounds, undo, resuming, Stop, the check command, slots and the Calendar hook. `STUDIO_FULL=1` also has the real bot play the kit demo.

Nothing here has run on live models yet. The critic (a local model comparing attempts side by side) and memory across jobs are next.
