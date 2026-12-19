# 25 Training data: real decisions for the next small Jev

Status: built (`jevh/training.py`), benched live on Laya v6 and Strata. Off by default. No checkpoint has been trained on it yet, so
whether it makes a better Laya is **not known**.

Laya was trained mostly on generated requests. When it learned from its own runs (DAgger on the desktop tool), the tool working alone
went from 43 to 101 of 150 held-out tasks on mock apps; a bench on real apps couldn't show that gain, since the worker covers for Jev
there. This keeps the same kind of data from everyday use, on the user's own computer.

## What is kept

```mermaid
flowchart LR
  J["Jev._ask<br/>every decision"] -->|"source jev or worker"| D[("training.db<br/>decisions")]
  T["SystemOneClient.ask<br/>in a worker's REPL"] -->|"source tool"| D
  H["Harness.turn"] --> U[("turns<br/>how it ended, what was said next")]
  D --> N["paragon training judge<br/>or the night shift, only when idle"]
  N --> G[("judgements")]
  N --> U
  F[("failures.db")] --> E["paragon training export"]
  D --> E
  G --> E
  U --> E
```

- **Decisions.** The state and questions as the model saw them, with the answers. `source` says who answered: `jev` (Laya in light
  mode), `worker` (a check light mode hands off) or `tool` (a tool's own Jev call, from the REPL's process, told where to write by
  `Harness.tool_env`).
- **Who can be a label.** Laya's own answer teaches Laya nothing, so `export` leaves those rows out until another model has answered
  them. A `worker` row is already a label: `light.ask` sends it as a fresh prompt with no conversation, so the worker is not
  marking its own work with the work in front of it.
- **Judgements.** `training.judge` puts what the small model decided to the strong model, one fresh prompt each, thinking off. It takes
  turns between decisions so the common ones don't use up the night, and asks each distinct question once. A reply it can't read counts
  as unusable and isn't asked again.
- **Turns.** How each ended, and what the user said next. `signal` is a quick regular expression; `said_wrong` is the strong model's
  reading of the next message. Use `said_wrong`: the quick read caught 1 of 8 on held-out messages. `failures.db` is joined on
  export, not copied, since its rows get triaged.

## It stays out of the way

- A write takes well under a millisecond and fails rather than waits (250 ms at most). A failed write is counted, and a turn never
  breaks over it.
- Judging replaces the one prompt a one-slot server holds. So it starts only after `judge.idle_minutes` with nothing going on and no
  busy slot, looks again before every question, and stops at once if a turn starts. `judge.hours` and `judge.per_night` limit the
  night shift, which runs in the dashboard when `judge.auto` is on.
- A prompt over `judge.max_prompt_chars` is never sent, and a state over `max_state_chars` is not kept. Past `max_mb` the oldest rows go.

## Private by default

It keeps what you ask for, word for word, which is why it is off until you turn it on. It sends nothing anywhere.

- Before writing: things shaped like keys and passwords, and base64 blobs, are masked.
- On export: also emails, phones, street addresses, ID numbers, IPs, user folders, tailnet names and `training.scrub_words`.
- **The patterns can't find every name or detail.** Treat an export as private. Weights can repeat what they were trained on, so don't
  publish a checkpoint trained on this data without reading the data first. Check a hosted model's terms before using its answers as
  labels for another model.

## Commands

    paragon training stats                  # rows per decision, how many judged, how often the small model agreed
    paragon training judge --limit 50       # ask the strong model now (only when idle)
    paragon training export out.jsonl       # state, questions, answers (the label), label, own, outcome; --all, --no-scrub, --since DAYS

The export has the shape `data/*_labelled.jsonl` has in the training code: `state`, `questions`, `answers`.

Turn it on in `~/.jevh/config.yaml`, then restart:

    training:
      enabled: true
      scrub_words: [Names, To, Mask]
      judge: {auto: true}

## Measured

`python evals/bench/training_capture.py`, 2026-11-04, Laya v6 on CPU, Strata (Qwen3.8-Flash-Next) as the strong model. Summaries beside it.

| Question | dev | held-out |
|---|---|---|
| Answers that differ with capture on | 0 of 240 | 0 of 76 |
| Time for one write, median / worst | 0.22 / 19.8 ms | 0.23 / 19.4 ms |
| Disk per row | 3.4 KB | 3.6 KB |
| Right skill Choice: small / strong | 78 / 82 of 83 | 20 / 27 of 27 |
| Right persona: small / strong | 35 / 35 of 37 | 34 / 35 of 38 |
| Strong model would teach a wrong answer the small one had right | 1 of 120 | 2 of 65 |
| Said it was wrong, strong model: caught, false alarms | 12/12, 0/14 | 8/8, 0/8 |
| Said it was wrong, quick read: caught, false alarms | 9/12, 1/14 | 1/8, 1/8 |
| Unusable replies | 0 of 120 | 0 of 66 |
| Time per judgement | 2.3 s | 2.1 s |

Full harness turns (`--stage e2e`, 4 requests, 2 runs each): no errors, and no more model calls with capture on (the worker's own count
varies more than any difference). A plain turn keeps 5 rows, a web search turn about 16, with the tool's own rows from its process.

One pass of the night shift, run live on two real turns in a throwaway folder: 11 decisions and 1 turn judged in 34 s, the correction
in the second turn read as `said_wrong`, and the export held no sign of the phone number or the name in `scrub_words`.

What this means: strong labels add the most on skills, and on routing they add little and can mislead a little. Keep the source
of each label and don't trust them blindly.

Limits: the cases are ones I wrote, and they are clean, short requests. Scoring covers route and the skill Choice only. Nothing here
measures a real night's run on real traffic or a checkpoint trained on this data, which is the test that counts. Semif wasn't run.

Guesses: `idle_minutes` 20, `per_night` 1500, `hours` 1 to 6, `max_mb` 2048, the 250 ms wait, the 0.7 word overlap for "repeated", and
the quick read's patterns. What would mean this is wrong: a turn slowed or changed with capture on, Strata's cache lost during the day,
or a checkpoint trained with this data doing no better than v6 on the same benches.
