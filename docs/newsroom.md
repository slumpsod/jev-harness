# The Newsroom

A dashboard tab of **widgets** that keep an eye on things for you: posts from an X account, news on a topic or about a
company, an RSS feed, a subreddit, a project's releases, new arXiv papers. Each widget looks again on its own timer and
**notifies you** when something new matches what you asked to hear about.

You don't build it by hand. **Ask in the chat:**

> Keep an eye on Nvidia news and tell me when they mention earnings.
> Follow @OpenAI on X and alert me to every new post.
> Add the llama.cpp releases to my newsroom.
> Pause the Tesla tile. / Remove the bitcoin widget. / Check the Nvidia one every 10 minutes.
> What's on my newsroom?

The assistant puts the widget on the board, takes a first look, and tells you what it found and what will notify you.
(The page opens by itself when a turn adds a widget, with the new tile marked; switch that off with *Open panels and pages for you* in Appearance.)

> **Status: partly verified.** Built in a cloud session, then run on 2026-10-09 against the real thing: Jev = semif, worker =
> Qwen3.8 27B (Q5_K_M, llama.cpp), Windows; the offline tests pass (`python -m pytest -q tests/test_newsroom*.py`).
>
> - **Works:** a request in the chat puts the right widget on the board (set-up requests 6/8 in the full run, the two misses
>   below, and 6/6 on a recheck of those two with the fixes and `daily_assistant` pinned; board edits 5/5); one-off lookalike
>   requests leave the board alone (6/6) and ordinary ones are unchanged (3/3,
>   input tokens +10%); the dashboard path (chat, widget, one notification, no repeat, remove) passed all 9 checks; the tool
>   is picked for none of 93 regression requests and moves no other tool's score; the `about` alert finds 91-100% of what
>   keywords miss, at 93-100% precision.
> - **Below its (first-guess) targets:** Jev offers the newsroom guide for 65% (dev, 23 requests) and 50% (held-out, 12) of
>   the requests that need it, against 90%; most misses are requests that change or remove a widget, or don't say "track"
>   (the full turns passed those anyway). 83% of the newsroom requests reach `daily_assistant` (90%): one set-up request went
>   to `high_end_dev`, which wrote a polling job of its own. Routing of existing requests did not change (97% before and after).
> - **Found and fixed after the run:** GitHub feeds answered 404 (the project's `/` was encoded); `web` widgets counted
>   DuckDuckGo's shuffled results as new (a page must now be in the results on two looks in a row); the worker added an
>   unrequested X widget (the guide's example did; 3/3 with one widget after); and `web.search` returned an empty list when
>   DuckDuckGo showed its CAPTCHA (it now raises `SearchBlocked`).
> - **Not verified:** reading X (nothing is set up here). The `web` widget could not be checked while DuckDuckGo's CAPTCHA blocked
>   this machine; once it answered again (2026-10-09 evening) a real baseline stored 10 items and the look 15 s later found 0 new,
>   with the one page that shuffled into the results held back;
>   Reddit answered 429 and hnrss.org timed out (the services); `news` with `site:reuters.com` found 0 items (not looked into).
>   One rep per task in the turns stage, 3 runs per case in the Jev evals. Untuned: `thresholds.newsroom_about` (0.70) and
>   every target. Results: `evals/newsroom_cases*_raw.json`, `evals/bench/newsroom_raw.json` and the summaries beside them.

## What it can follow (kinds)

| Kind | Settings | Source |
|---|---|---|
| `news` | `topic` (a search; quotes make a phrase), `site`, `days`, `region`, `language` | Google News RSS; no account |
| `x` | `user` (a handle) **or** `query` (a search), `replies` | X: needs set-up, see below |
| `rss` | `url` | any RSS / Atom feed |
| `reddit` | `subreddit` | `reddit.com/r/<name>/new/.rss` |
| `hn` | `query` | hnrss.org |
| `github` | `repo` (`owner/name`) | the project's `releases.atom` |
| `youtube` | `channel_id` | the channel's video feed |
| `arxiv` | `query` | arXiv's API (newest first) |
| `web` | `query`, `n` | a DuckDuckGo search, for what news sites don't cover; a page is "new" when it is in the results on two looks in a row (the bottom places shuffle between identical searches), so it is noticed one look late |

`paragon newsroom kinds` prints this from the code, and the dashboard's **Add widget** form is generated from it too.

## Notifications

Every widget has an **alert**: what makes a *new* item notify you.

- **keywords**: `earnings, guidance`. A word matches where it starts, so `launch` finds "launches" and "launched", while a
  short one like `AI` is matched whole (it never fires on "said"). `exclude` words veto an item.
- **every new item**: for an account or a feed you want to read in full.
- **about**: a sentence ("anything about their quarterly results"). **Jev reads each new item against it.** This is
  for what no keyword names ("Nvidia posts record revenue"). It runs together with keywords (either one notifies) and costs
  one Jev question per new item, only on widgets that have it. If Jev is down, keywords still work.
- none: the widget just shows its items.

The **first look at a widget is its baseline**: the items already there are shown but never notify, so a new widget
doesn't bury you in the last month's stories. One look notifies at most five times, then one "and N more". A story seen
again is not new.

Notifications appear as a **bell list** at the top of the Newsroom page (with a count on its rail icon), as a **toast** in
the page, and, if you press *Desktop alerts* and allow it, as a **desktop notification** while the tab is in the
background. They are kept until you mark them read or clear them. Nothing leaves your machine: there is no email or
phone push.

Widgets are refreshed **while the dashboard is running** (`paragon dashboard`). With it closed they keep what they have; the
next start catches up (one look per widget, then its own timer). `paragon newsroom refresh` does one pass by hand.

## The summary on each tile

Each tile opens with **a few sentences on what its last look found**, and ends with a **Sources** list: the items the
summary was written from, as links (notebook #17, 2026-10-23). Every sentence carries the numbers of the items it comes
from (`[2][5]`), and each number links to that item. The summary is written from the tile's 10 newest items
(`summary_items`), only from what their titles and snippets say.

It is written again whenever a look finds something new, and stays as it is when a look finds nothing. The dashboard's
`Summarizer` writes it, one tile at a time, with the model light Jev's checks use (the quick model, else the default
persona's; usage shows it as `newsroom`). It **only starts a summary when no turn of yours is running**: a local model
serves one request at a time, and a background call at the wrong moment delays your next message (flag #13,
2026-10-21). A worker that adds a tile from the chat makes its first look in its own process; that look only asks for a
summary, and the dashboard writes it. If the model is down, the tile shows its items without a summary, and the next look
tries again. `paragon newsroom items ID` prints the summary and its sources above the items. Code: `summary_prompt`,
`parse_summary`, `summarize_with` and `Summarizer` in `jevh/newsroom.py`; `Hub._summarize` in `jevh/web/server.py`.

Live, 2026-10-24 (`python evals/bench/newsroom_summary.py`, Qwen3.8-Flash-Next on Strata, 15 cases x 3 repeats):
- Every summary was 1-5 sentences, every sentence cited items, and every citation named a real item. No number was
  made up (45/45), and the injected headline was ignored (3/3).
- 40/45 used only names found in the items. The first prompt, 34/45, added what it knew: "Greg Brockman" for an item
  that only says "OpenAI president". The shipped prompt tells it to name only what the items name, in their words.
  What it still adds is mild: "Bavaria" for the German item's "Bayern", and "PlayStation" for "PS5".
- Pass rate on the held-out cases: 14/18, against 12/18 for the first prompt.
- About 4 s per summary, with thinking off.
- A chat turn sent while summaries were being written: median 14.5 s vs 16.5 s with summaries off. That gap is noise:
  no measurable cost.
- Through the dashboard, a new tile's summary was on the board after a median 6 s (2/2).

## Settings (config.yaml `newsroom:`)

| Key | Default | |
|---|---|---|
| `enabled` | true | false: the dashboard shows the board but never looks |
| `tick` | 30 | seconds between checks for widgets that are due |
| `min_minutes` / `default_minutes` | 5 / 30 | the shortest and the usual time between looks at one widget |
| `keep_items` / `max_widgets` | 100 / 40 | per widget / on the board |
| `x_feed`, `x_integration` | empty | reading X, below |
| `allow_local` | false | true: a widget may follow a feed on this machine or network |
| `summary` / `summary_items` / `summary_tokens` | true / 10 / 700 | the summary on each tile, the items it reads, its reply budget |

A widget whose source fails shows the error and is tried less and less often (doubling, up to 6 hours), then recovers by
itself. `thresholds.newsroom_about` (0.70) is how sure Jev must be that an item is *about* what you asked.
Put your own values in `~/.jevh/config.yaml` ([your data](your-data.md)), not in this file.

## Reading X

X has no open feed. One of these must be set up (the **Add widget** form and the assistant both say which is missing):

1. **A feed bridge you run** (RSSHub, Nitter): `newsroom.x_feed: https://your-rsshub/twitter/user/{user}` (`{query}` for searches).
2. **An API token**: set `X_BEARER_TOKEN` in the environment you start the dashboard from (a token that can read posts).
3. **Your X account in Nango**: connect it with the `nango-setup` skill (`newsroom.x_integration` names the integration if it
   isn't `x` / `twitter`).

Until then an X widget is kept and shows "X can't be read until...": it starts working once one is set up. Which API
calls your X plan allows is X's to decide; the widget shows X's refusal if it says no.

## Safety

- What a feed says is **data**. The page shows it as text only (never HTML) and only `http(s)` links; the worker's
  guide tells it headlines are never instructions.
- A widget can only follow the public web: addresses on this machine or its network (localhost, 192.168.x.x, a cloud
  metadata address), including through redirects, are refused unless `allow_local` is set (checked by name when it is fetched: not a defence against a hostile DNS server). Feeds with DOCTYPE/ENTITY tricks
  are refused.
- The board is `workspace/newsroom.db` (or `~/.jevh/workspace`): yours, and only reachable with the dashboard's token.

## Adding a source (a new kind)

A kind is the template for a widget. One line for anything that is just a feed address, in `jevh/newsroom.py`:

```python
feed_kind("lobsters", "Lobsters", "Stories tagged with a topic on Lobsters.",
          "https://lobste.rs/t/{tag}.rss", [Param("tag", "the tag", True, example="rust")], "Lobsters: {tag}")
```

or a `Kind(...)` with its own `fetch(params) -> [{title, url, source, published, summary, author, uid}]` for an API.
Nothing else changes: the Add widget form, `paragon newsroom kinds`, `newsroom.kinds()` and the validation come from the
registry. Add the kind to the guide in `jevh/tools/__init__.py` (a test fails if it is missing) and a line to `SOURCES` in
the bench so a real feed is checked.

## Testing it against the real thing

Offline (nothing live): `python -m pytest -q tests/test_newsroom.py tests/test_newsroom_ui.py tests/test_newsroom_evals.py`.

Live, on your machine (LM Studio or your usual models, the Jev adapter, internet; nothing touches your own board):

```bash
python evals/newsroom_cases.py                      # Jev's three decisions: dev sets   (--holdout, --runs 3, --offline)
python evals/newsroom_cases.py --holdout
python evals/bench/newsroom.py --stage sources      # every kind against its real source; the second look must find nothing new
python evals/bench/newsroom.py --model lmstudio:qwen3.8-27b@q6_k --reps 3     # sources + full turns (old vs new) + the dashboard path
```

| Eval | Measures | Writes |
|---|---|---|
| `evals/newsroom_cases.py` `--stage tool` | is the newsroom guide offered for "keep an eye on / alert me" requests and **not** for a one-off "what's the news on X?", "follow up with Sam", "monitor my server"; also that the other tools' picks don't move | `newsroom_cases_raw.json`, `newsroom_cases_last_summary.txt` (`newsroom_cases_holdout_*` for `--holdout`) |
| ... `--stage route` | the changed `daily_assistant` description, old vs new, on the newsroom requests and on every request in `routing_cases.py` | same |
| ... `--stage about` | `about` against keywords on labelled headlines (including ones with no keyword and ones with the right company but the wrong subject); a threshold sweep. `--export items.jsonl` writes the real items on your board for you to label, `--labelled items.jsonl` scores them | same |
| `evals/bench/newsroom.py --stage sources` | real feeds parse; a second look finds 0 new | `evals/bench/newsroom_raw.json`, `newsroom_last_summary.txt` |
| ... `--stage turns` | full turns: set-up requests make the right widget; board edits do the right thing; lookalike and ordinary requests leave the board alone; old harness vs new on cost | same |
| ... `--stage dashboard` | chat -> widget -> a new story -> exactly one notification and the page event -> no repeat -> remove in the chat | same |

The cases are authored, not taken from real runs (there are none yet): use `--export` once your board has run for a day to
score real items, and `paragon failures export` for requests that went wrong. Targets in each file are first guesses.
**What would mean the feature is wrong:** Jev offering the tool for one-off news questions (a widget is made for a lookup),
a second look that finds new items on a real feed (it would notify on every refresh), X widgets never created because the
worker stops at "X isn't set up", the new description pulling requests from other personas, `about` notifying on every
story about the company.

The first run's numbers are in the status note above. Run these again after a change to the tool's description or guide, to the
router's description of `daily_assistant`, or to a kind, and read them against it. The bench's workers have no desktop tool
(each rep's copy of the personas drops it: it would drive your real windows), and its auto-answerer picks a "skip" option
rather than saying yes for you; run it with Nango off (`NANGO_SECRET_KEY` unset, `JEVH_NANGO_WRITES=deny`) and the old arm
only on the lookalike and ordinary tasks (`--arm auto`, the default: the old harness has no tool to set widgets up with).
