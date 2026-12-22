# The dashboard's look

`paragon dashboard` is one page, `jevh/web/static/index.html`: markup, styles and script together. This page covers
how it is laid out, what you can change from the browser, and how to add a theme for everyone. (What each panel shows is in
the [README](../README.md#dashboard).)

## Panels and pages

The left rail (a bar along the bottom on a phone) opens two kinds of view:

- **Panels** (Inspector, Artifacts, Memory, Browser, History, Review, Notebook) open beside the chat, which stays in view.
  The same tab again, Esc or the X closes one.
- **Pages** (Newsroom, Calendar and Blueprint, below the rail's divider, and Settings, the sliders icon above Appearance) take the place of the chat
  and its panel, so they can use the whole width: the Newsroom's tiles fill as many columns as fit (a Large tile takes two),
  and Settings has its sections in a column of their own. **Chat** at the top of a page, Esc (outside a text field) or the
  page's rail button again goes back to the chat as you left it, scrolled where you were, with the panel that was open. A
  panel's tab also leaves the page. The chat is only hidden meanwhile: a running turn carries on.

A turn that adds a Newsroom widget opens the Newsroom page with the new tile marked, as a turn that makes a file opens the
Artifacts panel (switch both off with *Open panels and pages for you* in Appearance). In the page's script, `openPanel` and
`closePanel` drive the panels and `showPage` and `showChat` the pages (`S.tab` is the open panel, `S.view` is `"chat"` or
the page shown).

## Calendar

The calendar icon below the divider opens **Calendar**: a month view of tasks the assistant does on a day. Click a day, **Add task**:
a title, what the assistant should do, and when - a day (`today`, `tomorrow`, a date), an optional time, and an optional repeat
(`daily`, `weekdays at 8:30`, `every monday at 2pm`, a cron expression `30 8 * * 1-5`). The form says what it understood and when the
task runs next as you type, and refuses a repeat faster than every 5 minutes. A task can be pinned to one assistant or left to Jev's
routing. An assistant can put tasks on your calendar itself with its `calendar` tool.

Each run is a turn of its own in a new session, so it never touches the chat; **Runs** on a task shows what each one did (the answer,
how long, or why it failed) with **Open in chat** to carry on that session. **Run now** runs it at once without moving its day;
**Stop** ends a run; **Done** takes a one-off task off the calendar (**Undo done** puts it back), **Pause** keeps a task from
running. A finished run shows a toast and puts a count on the rail's calendar icon until you open the task's runs. Tasks only run
while the dashboard is open; one whose time passed while it was closed (or while you were mid-turn for more than 10 minutes) is
listed as *missed*, not run late. The old Cron page's jobs came over once, as repeating tasks. How it works:
[architecture/23-calendar.md](architecture/23-calendar.md). The same from a terminal: `paragon calendar`.


## Blueprint

The node icon below the divider opens **Blueprints**: teams of assistants that work through a job together. **New blueprint**
starts from a ready-made team or an empty one. In the editor, add assistants, say what each should do, and connect them in the
order they should work: drag from the dot on an assistant's right to the next one, or tick **Works after**. Each one sees your
request, its own part and what the ones before it made. The numbers show the order; the same number means they can work at the same
time.

**Repeat until it is good.** End the team with someone who reviews the work (or a saved review team), then drag from their right dot
**back** to where the next pass should start, usually the one who hands out the work. You can also click the reviewer and choose this under **When
it is done**. A dashed line shows the repeat, and **Passes at most** sets how many. If the reviewer finds problems, the one you went back to gets the whole
review and everyone from there on works again on what is already made. It stops as soon as the reviewer is satisfied. The passes share the
team's time limit. While it runs the card says which pass it is on.

**Team settings** has how many work **at the same time** (one, 2, 4 or 8), who decides the order (the drawing, or a leader that
hands out the work), what happens if one fails, and the check at the end. If you choose more than your model server answers at
once, the others wait for their turn; the page says when that applies.

When more than one works at a time, they share a **team board**: each tells the others the names, formats and files it settles on,
and is warned before two of them write the same file. You can read the board above **Activity** and in **Results**, or turn it off in
**Team settings** (*Let them share notes while they work*).

**Run** (it saves your changes first) asks what the team should do. A bar shows who is working and how far they are, **Activity**
shows each step, and **Stop** ends it. When it is done, **Results** has the answer and each assistant's own, with **Continue in the
chat**. Nobody can answer the team's questions while it works, so put everything it needs in the request. Under **More**, a team
can be used as a step in other teams, or deleted (not while another team uses it). You can also ask in the chat ("make a team
for X"): the assistant only does this when you ask, and the team lands here for you to review and run. How it works:
[architecture/26-blueprint.md](architecture/26-blueprint.md). The same from a terminal: `paragon blueprint`.

## The chat bar

Under the message box: the persona (**Jev routes**, or one pinned), the model tier (**Jev decides**, fast or strong), the
**thinking level**, Watch browser, the project folder and the context ring.

**Thinking** is how long the model thinks before it answers (`thinking.level`). Unlike the Settings page it needs no Save:
a choice is saved at once (`POST /api/config/thinking`, into `workspace/settings.yaml`), even while a turn runs. A task
already running keeps the level it started with; the next task or hand-off uses the new one. Every open page, phone and
app hears of it (a `thinking` event) and shows the new choice. System One (Jev) does not choose it.

- **Auto** sends nothing, so the model uses its own default (Qwen3.8 on Strata thinks at xhigh, its most).
- **None**, **Low**, **Medium** and **High** are sent with every request as `reasoning_effort`; Strata, vLLM, llama.cpp and
  OpenAI's reasoning models read it. A Claude model gets the level as its effort, and None turns its thinking off. A model
  whose own block sets a level keeps it. Light Jev's quick side questions and the Newsroom's summaries keep thinking off
  whatever this says.

Measured live, 2026-10-24 (Qwen3.8 on Strata, `python evals/bench/thinking_level.py`, 3 repeats): on everyday tasks,
**Auto** passed 24/24 at a median 33 s; **Medium** 21/24 at 22 s (a third faster; its misses were real slips such as
computing F(39) for F(40)); **Low** about the same as Medium; **None** 23/24 at 22 s on tasks where code does the work, but
only 16/36 on questions it must reason through. **High** is the same as Auto on Strata. Auto stays the default; Medium is
the faster choice when an occasional slip is acceptable.

## Artifacts

The Artifacts panel shows a file the same way on a phone as on a computer (`jevh/web/preview.py`):

- **Pictures, video and audio** play in place. A format the browser can't play (an `.avi`, usually) gets a card with a download.
- **PDF, Word, Excel, PowerPoint, EPUB and TIFF** become one picture per page on the server, drawn as you scroll to it, so an iPhone
  shows every page of a PDF. Office files are drawn from their text and structure, so expect the words, not the exact layout.
- **Markdown** is rendered, **CSV** is a table (the first 500 rows), other **text** shows its first 200 KB, and a **zip** lists what
  is inside.
- **Web pages** run sandboxed, opened where they were built, so their neighbouring files and what their scripts load are there.
- **Anything else** gets a card saying what it is, with a download.

A preview link carries a capability for that one session instead of the API token, because a media player or a sandboxed frame
may send no cookie, and a generated page can read its own address. It is read-only, never serves the harness's own files in the
session, and stops working when the dashboard restarts. Live check: `python evals/bench/artifact_preview.py`.

## Sending files

The paperclip at the left of the message box attaches photos, screenshots, PDFs and other files (images, PDFs, text, CSV
and Office files; up to 25 MB each, 10 with a message). Pasting a screenshot into the box or dropping files on the chat
does the same. Each file uploads at once (`POST /api/upload?name=...`, the body is the file, behind the same token,
origin and sign-in checks as every other `/api/` call) into the session's folder, `workspace/sessions/<id>/uploads/`;
the tray above the text shows them, and Send waits until they are up. The message then goes with their paths
(`/api/chat` or `/api/answer` take `files: [...]`, which must be this session's uploads), and the request the harness runs
is your text followed by a note naming each file (`jevh/web/uploads.py`): routing, Jev's tool pick, the worker and the
session's memory all see that a file came with it. The worker opens it from there, and looks at a picture or a scanned
PDF with `look_at(path, question)` (its own model, when that model takes images). In the chat a picture shows as a
thumbnail and anything else as a chip; the page reads the note back out of the message. Files sent while a task runs are
added to that task (never answered aside as a question about its progress); `/queue` with files queues them with the
request. On a phone, the button opens the photo library or the camera. The orb's small chat has no attach button.

## Appearance

The palette at the bottom of the left rail opens **Appearance**. Choices apply as you click, and are kept in
this browser (`localStorage`, key `jevh.ui`), not in `config.yaml`: they are about one screen, not the harness.
**Reset** puts everything back.

| Setting | Choices |
|---|---|
| Theme | Aurora (frosted glass, follows your system's light/dark), Sumi-e (ink and a vermilion seal), Paper (a typewritten ledger), Clay (warm daylight, serif answers), Obsidian (graphite and gold), Nocturne (indigo and violet), Phosphor (a green terminal) |
| Accent | the theme's own, eight presets, or any colour |
| Type | the theme's own, Sans, Serif or Mono; text size Small, Medium or Large |
| Layout | chat width Narrow, Medium or Wide; Cozy or Compact spacing; Sharp, Soft or Round corners (default: the theme's) |
| Tool calls in the chat | **Compact** (one sentence, one click for steps), **Steps** (steps listed), **Verbatim** (every step opens with its code and output), **Hidden** (only a live status line) |
| Open live thinking | show the model's reasoning, as plain text, while it streams, instead of a folded "Thinking" line with its last sentence |
| Open panels and pages for you | open the Browser panel when the browser goes live, Artifacts when a turn makes a file, and the Newsroom page when it adds a widget |
| Visual effects | glass blur, glow and paper grain; off is flatter and lighter on a weak GPU |

The panel's width is remembered when you drag its edge. The expand button next to the X makes it nearly full width.

## Settings

The sliders icon at the bottom of the rail opens the **Settings** page. Its sections (a list on the left; a row of buttons at
the top on a phone; the arrow keys move between them) are:

| Section | What is in it |
|---|---|
| Models and search | the choices below |
| Devices | your other computers the assistant can use (pair one with a code, rename it, remove it), and signing in: accounts, invite links, passwords. In the desktop app on another computer, a "This computer" card. See [devices.md](devices.md). |
| Status | each model server (LM Studio, a llama.cpp server), the Jev adapter and backend, ComfyUI, the GPUs, add-ons that were skipped, and LM Studio's model swaps. The three dots at the top of the chat show the same at a glance and open this section. |
| Updates | the harness version on disk, the update channel, new commits on GitHub, **Update now** and **Undo update**. A count on the Settings icon (and on this section) says how many commits are new. Once the code on disk is not what is running (an update or undo here, or `paragon update`, a `git pull` or a merge in a terminal), **Restart now** starts the harness again on it: see below. |

Settings opens on the section it was last on. **Models and search** holds the few choices that are easy to get wrong in YAML.
Appearance is about this screen and stays in your browser; these belong to the harness, so they are saved on this machine and
apply to every browser, the phone page and the command line.

| Setting | What it does |
|---|---|
| Model | The model every assistant runs on (`models.strong`). "Each assistant's own" leaves each one on the model in its persona file. The list is what your local servers say they serve (LM Studio's models, loaded or not; the model a llama.cpp server has loaded); "Other" takes any `provider:model`, such as `anthropic:claude-opus-5-5`. |
| Quick model | Where Jev sends easy tasks (`models.fast`). Off: every task uses the main model. |
| Chat glass | How see-through the desktop app's orb chat is (`appearance.orb_glass`, 0 to 100). Unlike the rest, it is saved as soon as you let go of the slider, even while a turn runs, and every signed-in app's orb picks it up. The strip under it previews the look. |
| Chat hotkey | The keys that show and hide the orb's chat from any app (`appearance.orb_hotkey`, Alt+Win+J until you change it; Turn off for none). Click the box and press the keys; saved at once, like the glass. In the desktop app it says whether this computer could take them, or that another app already holds them. |
| Limits | **Team time limit** (`blueprint.timeout_minutes`) and **Team worker steps** (`blueprint.max_steps`) for Blueprint teams; **Assistant steps** (`limits.max_steps`) for the chat and Calendar tasks; **Calendar task time limit** (`calendar.timeout_minutes`); **Code time limit** (`limits.repl_timeout`). "Each assistant's own" leaves the steps to the persona (usually 300); `/goal` keeps its own. Used from the next run: a team already running keeps the limit it started with. |
| Web search | The engine behind `web.search` and `web.ask` (workers) and the Newsroom's web widgets. **DuckDuckGo** needs nothing (it reads a web page, which can ask for a human check). **SearXNG** takes your server's address; its `settings.yml` must allow the `json` format. **Brave Search** takes an API key (api.search.brave.com has a free plan). **Test search** runs one real search with what is on the page, before you save. |

Save sends only what you changed, and refuses a choice that cannot work in plain words (an unknown provider, a missing address
or key). It is refused while a turn is running: the turn keeps the model it has. What you save applies from your next message;
the first one may wait while a model loads. **Reset** forgets everything saved here, so the config files decide again.

They are saved in `workspace/settings.yaml`, which is read last: a choice made here wins over `config.yaml`,
`~/.jevh/config.yaml` and `config.local.yaml`, and those files (and their comments) are never rewritten. Only `models`, `thinking` (the chat bar's
picker), `search`, `jev` and `appearance` are read from it. It can hold a Brave key, so it is created readable by your user account only, and the page is never
sent the key back (it says "saved"). A dashboard started with `--model` ignores the two model choices, and says so.

### Restart now

An update changes the files, but the running harness keeps the code it loaded. **Restart now** (`POST /api/restart`) loads
the new code without a terminal: the dashboard starts a small helper (`python -m jevh.restart`, `jevh/restart.py`) that
waits for the dashboard's process to exit (and ends it if it hasn't within 30 s), waits for the port to free, then runs the
same command line again, in the same folder with the same environment. The page waits for it to come back and reloads
(sign-ins survive it; the chat replays as after any restart). It is refused while a turn or a scheduled job runs, and no
turn can start once it has begun.

- In the **desktop app** the whole app restarts: its window closes and opens again (in the tray if that is where it was).
- **`paragon dashboard` in a terminal** comes back in a new console window (Windows). Started hidden, or on Linux or macOS, it
  comes back in the background, its output in `workspace/restart-output.log` (the last restart's). `workspace/restart.log`
  says what each restart did and how long the old process took to exit: usually under a second, longer while a request is
  still running (the Status section's probes can take 15 s), since the server finishes what it is doing first.
- A dashboard served some other way (a test client, an embedding) says it can't restart itself, and the card keeps the
  manual instructions.

## How tool calls become a sentence

The page never receives a "tool call" event: the worker's `code` event carries the Python it ran, and the
`output` event what it printed. `parseOps()` reads the code for the calls the REPL offers (`project.read`,
`web.search`, `browser.goto`, `request(...)`, `save_artifact(...)`, a shell command, a file write, ...) and gives
each a category, a past and a present tense, and a short detail (the path, the query, the host, a command's first
words). A step with none of them shows as "Ran some code". The turn's sentence counts the categories ("looked at 3
files, edited 2 files"). To teach it a new tool, add a row to `OPT` (and a phrase to `CATS` if it needs its own
words) in the page's script.

## Adding a theme

A theme is one CSS block and one entry in the picker, so it is a small change.

1. In `index.html`, add a block that fills every colour slot (copy `Obsidian` and change the values):
   `:root[data-theme="mine"] { --bg: ...; --surface: ...; --surface2: ...; --surface3: ...; --text: ...; --muted: ...;
   --faint: ...; --line: ...; --line2: ...; --accent: ...; --accent2: ...; --on-accent: ...; --grad: ...; --user-bg: ...;
   --user-text: ...; --user-border: ...; --shadow: ...; }`. Optional slots: `--ambient` (background glows),
   `--grain` and `--grain-o` (paper noise), `--blur` (frosted glass), `--glow`, `--av-r` (avatar shape), and the
   three font slots `--font-body`, `--font-display`, `--font-answer`.
2. Add `{id: "mine", name: "Mine", note: "One line", scheme: "dark", corners: "soft", pv: [bg, surface, text, accent]}`
   to `THEMES` in the `<head>` script (`scheme` is `"light"`, `"dark"` or `"auto"`; `pv` colours the picker's preview).
3. For anything a theme can't do with colours alone (Paper's hard shadows, Phosphor's prompt character), add rules
   under `:root[data-theme="mine"]` in the "Theme details" section.

`tests/test_dashboard_page.py` fails if a theme is in the picker without a CSS block or leaves a slot empty.
Run `python -m pytest -q tests/test_dashboard_page.py tests/test_dashboard_ui.py`; the second drives the page in
Chromium (skipped when Playwright's Chromium isn't installed).

Nothing here is loaded from the internet: fonts are system stacks, so the dashboard looks the same offline.
