# 24 Tiers: what Jev reads first

Status: built (`jevh/tiers.py`) and benched live on Laya, the CPU Jev. Not benched on semif. Off until `paragon assign` has run once.
Numbers: see [Measured](#measured).

The problem: every learned skill matched `learned-*` in every persona's `skills_allowed`, so routing first saved nothing.
With 28 skills offered, picking one took 3 ranking calls and a fits call, and it grows with every skill the harness learns.

## The rule

```mermaid
flowchart TD
  R["Jev.route_tiered: one Choice<br/>first-tier personas + second-tier personas that share a word with the request"] --> S
  S["Jev.pick_skills: one Choice, at most 15 seats<br/>the persona's first tier + second-tier skills that share a word with the request"]
  S -->|"a skill fits"| W["worker"]
  S -->|"nothing fits"| W
  W --> U["Tiers.touch: what was used moves to the first tier;<br/>a skill found in the second tier joins this persona's own"]
```

- **A skill's home.** `Forge.assign_skill`: Jev chooses among the personas allowed the skill (`skills_allowed` stays a fence),
  and a persona it nearly as much suits (`tiers.share`) shares it. Only one persona allowed: no call. "None of these" at or above
  `thresholds.skill_misfit`: a misfit, and a persona is drafted for it. Stored in `<workspace>/tiers.db`, not in the skill's file, so
  stock skills stay untouched.
- **A persona's tiers** (`Tiers.skill_shelves`). First: its own skills used within `skill_idle_days`, always at least its
  `skill_keep` latest, and any skill Jev has not looked at yet. Second: everything else it may be offered. **First + second is
  exactly what `Persona.offered_skill` allows**, so tiers never show a persona something it could not see before, and never take
  anything away.
- **Personas** (`Tiers.persona_shelves`). The same by date, with `persona_idle_days` and `persona_keep`. The default persona and the
  one the conversation is with never move back. Hand-off suggestions (`Jev.collab`) read the first tier only, since they ask one
  question per persona. With `persona_keep` at 8, nothing moves back until a machine has more than 8 personas.
- **The word shortlist** (`tiers.shortlist`, `tiers.seats`) is what makes a huge second tier affordable: no Jev call compares words.
  The cost is that a request sharing no word with the skill it needs does not find it. A persona's words include the descriptions
  of the skills it is home to (`Tiers.persona_docs`).
- **One Choice, not a fallback.** The second tier's entries sit in the same Choice as the first (`limits.tier_seats`, with 5 seats
  kept for them). The first design read the second tier only when nothing in the first fit, and it measured badly: a wrong skill
  from the first tier usually won first, so a moved-back skill was found 24 times of 62. In one Choice it is found 59 of 62.
- **Used = picked.** A skill counts as used when Jev loads it for a task, a persona when it runs a task. Dates survive restarts and
  are shared by every dashboard on the machine. The first `assign` dates the personas from memory. Skills have no history, so
  their clock starts at the assignment.

## New personas for misfits

`assign_skill` drafts one through the usual `Forge._create`: the same model call, routing gate, near-duplicate check,
`max_live_drafts` and review as [15 Persona creation](15-persona-creation.md). One difference: the skill is not **owned** by the
draft. Ownership would hide it from every other persona, and a draft has no tools until you widen them, so a skill that needs a
browser would be stuck with a persona that has none. A misfit whose draft does not go live stays in everyone's second tier.
A skill a persona lists by its exact name is never a misfit.

Not done on a turn: a stock skill or an old skill is only looked at by `paragon assign` (or `/assign`); a skill learned on a turn gets
its home straight after that turn, in the learning thread.

## Commands

    paragon assign --dry-run     # where each skill would go; writes nothing, drafts nothing, no worker model
    paragon assign               # assign the ones not looked at yet, and draft personas for misfits
    paragon assign --fresh       # look at them all again (after adding personas)
    paragon assign --no-create   # misfits stay in the second tier

In the CLI: `/assign [dry] [fresh]`, and `/tiers` shows what each persona reads first. `tiers.enabled: false` turns it all off.

## Measured

`python evals/skill_tier_cases.py`, 2026-11-04, Laya v6 on CPU, at the thresholds below. Laya repeats exactly, so one rep of each case.
"Today" is the code before tiers at the settings it shipped with. The summaries are beside the bench.

| The skill step, after the right persona | today, dev | tiers, dev | today, held-out | tiers, held-out |
|---|---|---|---|---|
| right skill | 65/68 | 62/68 | 27/28 | 22/28 |
| rightly loads nothing | 12/15 | 14/15 | 7/10 | 9/10 |
| Jev calls | 5.02 | 1.89 | 5.74 | 1.82 |
| tokens | 2436 | 963 | 2754 | 913 |
| seconds | 1.07 | 0.41 | 1.21 | 0.39 |
| moved-back skill found | | 57/62 | | 21/28 |

- **40 of Jed's real requests against the real skills:** 37 get the same pick as reading everything. Calls 3.58 to 1.52, tokens 2512 to
  1177, 1.12 s to 0.52 s.
- **35 personas and 420 skills:** route and skills together, 33.0 calls to 3.0, 8746 tokens to 838, 4.2 s to 0.4 s, and every case still
  found its persona and skill.
- **Full harness turns, 4 requests, one run each at `skill_fits` 0.05, Strata working:** the right skill or none 4/4 in both arms. Jev
  calls per turn 8.2 to 5.8, tokens 4160 to 3083. The whole turn's time is the worker's and varies far more than this saves.
- **Worse:** some of those lost hits are the setting and some are tiers: reading everything at these settings finds 63/68 and 25/28.
  A request that shares no word with the skill it needs has no seat (held-out `h-attach`, `h-appt`). A moved-back persona reaches its
  own requests 5/8 against 7/8 on held-out, 15/16 both on dev, and takes no one else's.

### Laya's thresholds

`jev.light.thresholds`, for v6 only. Retune after any new checkpoint: `skill_fits` 0.20, right for v2, took v6 to 55/68. From the evals
on v6, dev cases first, then held-out where the eval has them, changed only where the gain was clear:

| Threshold | was | now | dev | held-out |
|---|---|---|---|---|
| `skill_none_veto` | 0.90 | 0.80 | fewer needless loads | fewer needless loads |
| `skill_fits` | 0.08 | 0.12 | see below | see below |
| `skill_misfit` | 0.60 | 0.70 | good skills called misfits 4 to 2 | 4 to 2, misfits caught 10/11 to 9/11 |
| `memory` | 0.20 | 0.25 | exact 83% to 94%, leaks 3 to 1 | no held-out set |
| `tier_strong` | 0.55 | 0.35 | hard tasks sent to fast 2 to 0 | no held-out set |
| `tool` | 0.65 | 0.70 | 67/75, needless 1 (0.60: 65/75, needless 6) | 16/18 both |
| `interject_status` | 0.40 | 0.50 | 66/68 both | 38/40 to 39/40 |
| `newsroom_about` | 0.70 | 0.30 | recall 80% to 93%, precision 92% to 93% | recall 38% to 100%, precision 100% |

`skill_fits` on v6, with `skill_none_veto` at 0.80 (read from saved answers; a live run differs by a case):

| `skill_fits` | right skill, dev | loads nothing, dev | right skill, held-out | loads nothing, held-out | loads, of 40 real requests |
|---|---|---|---|---|---|
| 0.05 | 68/68 | 13/15 | 24/28 | 7/10 | 21 |
| 0.08 | 65/68 | 13/15 | 24/28 | 8/10 | 19 |
| 0.12 | 63/68 | 14/15 | 22/28 | 9/10 | 13 |
| 0.20 | 55/68 | 15/15 | 20/28 | 9/10 | 8 |

The cases favour 0.05, but reading the real requests by hand it loads `workout-programming` for "change the max number of steps". The
real requests have no labels, so 0.12 is a judgement call from reading them, not a measured best, and it still loads some wrong skills.
Choosing `interject_status` used the held-out set to break a tie on dev. `tier_strong` and `memory` rest on one set each, 43 and 18 cases.

Not retuned on v6: `route`, `collab`, `no_fit`, `orphan`, `mcp_server`, `mcp_fits`, `approve`, `tiers.share`, the 5 reserved seats.

v6 is not better than v4 on tiers. At `skill_fits` 0.08, v4 found 67/68 and 26/28 against v6's 65/68 and 24/28; at 0.12 they tie (63/68,
and 23/28 against 22/28). v4 placed homes right 96% of the time against v6's 91% dev and 89% held-out. v6 is live for the desktop tool. With these thresholds v6 places homes right 94% dev, 92% held-out.

Guesses nothing has tested over real time: `skill_idle_days` 30, `persona_idle_days` 60, `skill_keep` 5, `persona_keep` 8. Not benched on
semif. What would mean this is wrong: real use where people find a skill was not loaded and it had moved back, or a moved-back persona
stops being reached for its own subject.
