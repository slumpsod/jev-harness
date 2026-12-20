# 08 · Tools and their own Jev loops

Tools are Python modules imported into a worker's REPL under their name (`init` op,
`repl/server.py:394`). Jev picks per task which tools' **guides** go into the prompt (step
`tools`). All of the persona's tools are importable either way. The tools run inside the REPL
process. Several of them run their own Jev loops, talking straight to the adapter
([02](02-jev-decisions.md#tool-side-decisions-inside-the-repl-recorded-as-kind-jev_tools)).

| Tool | Module | Talks to | Jev loop | Harness callbacks |
|---|---|---|---|---|
| `browser` | `tools/browser.py` | Chromium via Playwright (own thread) | `do()`: pick element / value / option, button checks, done-checks | `look` → the worker's model sees a screenshot |
| `desktop` | `tools/desktop.py` + `tools/_winui.py` | Windows UI Automation: any app on the user's computer ([19](19-desktop.md)) | `do()`: pick window / control / value / dropdown option, button checks, done-checks; `where()`; `read()` passages | `look` → the worker's model sees a screenshot |
| `web` | `tools/web.py` | DuckDuckGo HTML, any page | result ranking, passage picking | — |
| `project` | `tools/project.py` + `tools/rules.py` | the user's project folder, shell | `find` / `find_files` ranking; rule enforcer on every edit | — |
| `nango` | `tools/nango.py` + `tools/nango_setup.py` | Nango API proxy → the user's apps; Docker, the Nango on this machine, the providers' consoles | — | `ask_user` for every change, and for setup (the secret one is hidden) |
| `newsroom` | `tools/newsroom.py` over `newsroom.py` | `workspace/newsroom.db`; feeds, Google News, X (token / Nango / a bridge) when it takes a widget's first look ([20](20-newsroom.md)) | — (Jev's `about` judgement runs in the dashboard's timer, not here) | — |
| `comfy` | `tools/comfy.py` (+ `comfy.art`: `tools/comfy_art.py`, workflows in `tools/comfy_workflows/`) | ComfyUI `:8188` | — | — (`comfy.art` calls `look_at` nowhere itself: the skill `comfyui-game-art` tells the worker when to look) |
| MCP | `mcp.py` (in the harness) | stdio JSON-RPC servers | `mcp_rank` / `mcp_fits` at task setup | `mcp(key, **args)` callback |

## browser.do(goal): the Jev-driven browser loop

The worker states **one outcome**, and Jev picks every click. The worker's model never reads a
page snapshot. Each call runs on the browser's own thread (`_run`, `tools/browser.py:1283`).

```mermaid
flowchart TD
  S["do(goal, values, max_actions=8)<br/>tools/browser.py:837"] --> O["observe(): settle, list elements,<br/>wait while a new page grows"]
  O --> BW{"bot wall text?<br/>(regex)"}
  BW -- yes --> R1["blocked"]
  BW -- no --> AF{"a given value obviously<br/>matches an empty field?"}
  AF -- yes --> FILL["type it (no Jev)"] --> O
  AF -- no --> Q["Jev choice Q_TARGET over elements<br/>+ scroll / back / none<br/>extras: done, error, blocked, login<br/>(> 16 options: Q_GROUP first)"]
  Q --> D{"done ≥ 0.9?<br/>(capped at 0.29 if the goal says<br/>save/submit and nothing was sent)"}
  D -- yes --> R2["done"]
  D -- no --> E{"error ≥ .7 / blocked ≥ .85 /<br/>login ≥ .7?"}
  E -- yes --> R3["error / blocked / needs_login"]
  E -- no --> N{"best = none?"}
  N -- yes --> R4["done / likely_done / stuck"]
  N -- no --> AMB{"best < 0.2?"}
  AMB -- yes --> R5["ambiguous + candidates"]
  AMB -- no --> K{"element kind"}
  K -- "field" --> V["Jev Q_VALUE: which value<br/>(or quoted text in the goal)"]
  V -- missing --> R6["needs_value"]
  K -- "dropdown" --> OP["Jev: which option"]
  K -- "button" --> BT["Jev wanted / irreversible / pending"]
  BT -- "not wanted or form not ready" --> DEF["defer this button"] --> O
  BT -- irreversible --> R7["needs_confirmation<br/>(retry with allow_irreversible=True<br/>after ask_user)"]
  K -- "link / other" --> ACT
  V --> ACT
  OP --> ACT
  BT -- ok --> ACT
  ACT["act via Playwright<br/>(outlined and paused if watched)"] --> CH{"page changed?"}
  CH -- "no (3×)" --> R8["stuck"]
  CH -- "search thrown away" --> R1
  CH -- yes --> O
```

Every result is `{status, goal, url, title, actions, note, page (1.2k), p, jev_calls,
jev_seconds, seconds}`. When Jev couldn't finish, it adds `candidates` (numbered elements), so the
worker can act itself with `browser.click(i)` / `fill(i, text)` / `select(i, option)`.

`browser.test(url, steps, expect)` runs `do()` per step with `act_first`, then checks `expect`
with two nouls (`shows ≥ .55` and `holds ≥ .6`) and reports JS and console errors. With the
dashboard's "Watch browser" on, the browser runs with a CDP port (`JEVH_BROWSER_DOCK`), and the
dashboard mirrors it and passes the user's clicks back ([10](10-observability.md)).

**A watched browser is the user's own Chrome** (or Edge), not Playwright's headless Chromium. Sites that sign people
in refuse the automated one: Playwright's headless browser says `HeadlessChrome` in its user agent, has
`navigator.webdriver` on and no `window.chrome`, and Google answers a sign-in from it with "this browser or app may not
be secure" (Facebook is similar). So a watched session (a window, or docked) starts the installed Chrome normally
(`tools/browser.py` `chrome_args`: its own debugging port and profile folder, no `--headless`, no
`--enable-automation`, the real user agent; docked, the window is placed off every screen and kept painting) and
attaches to it with `connect_over_cdp`. It is the same browser the user would open by hand, so they sign in on it
themselves through the Browser panel (the model never types a password), and its profile (`browser-profile/chrome/`,
when `browser_mode()` asked to stay signed in) keeps them signed in. Nothing is spoofed or patched; if a service still
refuses it, the fallback is the user's own browser (`open_page(url)`). `JEVH_BROWSER_EXE` names another program,
`JEVH_BROWSER_REAL=0` goes back to the bundled Chromium, which is also what is used when no Chrome is installed or the
one found will not start (a profile already open in another Chrome, a root container). Headless runs (the evals, the
final() gate's page check) are unchanged.

**Which tab the panel shows, and the tool works on (2026-10-18).** Both take the same one (`tools/browser.py`
`front_page`): a pop-up (a tab or window a page opened, by Chrome's `openerId`) is in front of its opener while it is
open; among the rest, the tab Chrome showed last, which its `/json/list` puts first (the opener again when a pop-up
closes itself; a pop-up gone from that list counts as closed even before Playwright hears of it). Each Playwright page is
matched by its target id. A connection's own page list is no guide: it is in no fixed order, and a fresh connection
lists the first tab last; `/json/list` alone isn't either, as attaching to a browser whose pop-up is a window of its own
can move the opener to the top of it. The panel used to show "the
last page listed" and reconnect after any failed picture (one taken mid-navigation fails), so signing in to Facebook in a
second tab flipped it back to the first tab, and the user's typing went there too (session 20261011-203023-3e47); now it
reconnects only when the connection is gone. The tool followed the newest tab but stayed on a pop-up that had closed
itself ("Target page has been closed" on the next call), and a kept browser's next turn picked its tab by list order.
`evals/bench/browser_dock.py` replays these on local pages with real Chrome and the real BrowserDock;
`browser_dock_e2e.py` runs full turns where the bench signs in through the panel. Verified on local pages only, not yet
on a real Facebook or Google sign-in.

**A tool whose packages are missing** (`tools/__init__.py` `NEEDS`): at start the harness lists, in its problems (the
dashboard's Status tab, the CLI's first lines), each tool a persona uses that the worker's Python can't import - Playwright
for `browser` (and the dashboard's Browser panel), comtypes and Pillow for `desktop` - and Playwright's own Chromium when
an unwatched browser would need it, each with the exact command (`"<that python>" -m pip install playwright`). Called
anyway, the tool raises `ToolUnavailable`, which tells the worker not to install anything and to give the user the
command (live, session 20261009-201253-5345: it pip-installed Playwright into the harness's venv itself).

**Forms on big consoles (Google Cloud's consent screen, 2026-10-05).** A live Gmail setup showed what a `do()` over a
long form needs, and `tests/test_browser.py` replays it on `evals/browser_site/consent.html`:

- *A value never goes into a site-wide search box.* Elements inside a header, nav, footer or search landmark carry
  `nav`; the "one value, one empty field" fallback ignores them (it typed "User support email" into the console's header
  search and left the form). A value also is not typed into a field that already holds something while the value belongs
  to another control, and the same text is not typed again into a field that holds it.
- *Custom dropdowns.* A control that opens a menu of `role=option` items (not a `<select>`) is filled by label like a
  text field (`values={"User support email": "..."}`), and `browser.select(i, option)` opens it and clicks the
  option, or says which options the menu has.
- *Links that lead away.* "Skip to main content", "Learn more", help and feedback links are not offered to Jev unless
  the goal names them; while values are being filled in, the site's own navigation is not offered either, and a click that
  nevertheless left for another site goes back (and is noted in `actions`).
- *Numbers follow controls.* Every look at the page (`read()`, a `do()`) renumbers the elements, so `click(i)`,
  `fill(i, ...)`, `select(i, ...)` find the control the worker was shown (by kind, label and context) before acting, or
  say "call browser.elements() again" when it is gone or there are several.
- *Later turns.* `nango.browser_mode()` leaves `browser-mode.json` in the session folder; the next turns' browsers start
  docked with the same profile (their REPL is a new process: before, the browser came up signed out on a blank page).
  The watched Chrome is closed with a `Browser.close`, which makes Chrome write its cookies out.

**Bot checks stop the tool only when you switch that on; it is off by default.** A page that reads like a bot check
(`BOT_WALL`: "Just a moment...", "Press & Hold", "verify you are human", captcha...) is looked at 4 times 2 s apart, then
`do()` and the direct actions answer `blocked`; a site turning away 3 of its own data requests (HTTP 403/429/435/456) is
blocked too; `browser.hold()` refuses outright. On this experimental branch the model is no longer told to hand a bot check
to the user or to stop: the tool guide (`jevh/tools/__init__.py`), the `blocked` note (`BLOCKED_NOTE`, now just "the site shows
a bot check (...)"), `hold()`'s docstring, the refused-requests note and the thrown-away-search note (`STRIPPED_NOTE`, now
just what the site did) carry no such instruction, so what the model does
about a bot check is down to the model itself. One config setting (set it in `config.local.yaml` or `~/.jevh/config.yaml`) decides where
this applies; it is `bot_check_exempt(url)` in `jevh/tools/browser.py`:

- `tools.browser_bot_check` (default `false`) is the switch for **every** site. `true` means bot checks stop the tool on
  every site; `false` (e.g. to test a site that sits behind a bot check) means no bot check stops the tool anywhere. It only
  stops the tool from stopping: it does nothing to get past a check, so a real challenge still needs a person. Jev's
  separate "something on the page blocks progress" question (`Q_BLOCKED`, before a task's first action) no longer counts a
  bot check, captcha or "verify you are human" page as a blocker on this branch (a paywall or a no-permission page still
  is), so it does not end `do()` on one either; the measurements are in the comment above `Q_BLOCKED`.

It reaches a task's REPL only from config (`JEVH_BROWSER_BOT_CHECK`, always set by the orchestrator, so a variable left in
the shell cannot change it; anything but an explicit on leaves the stop off) and is read once when the tool loads, so a
change applies from the next task. It is a guard against mistakes, not a sandbox: code in the REPL could change it, as it
could change anything in that process.

## web.ask(question)

```mermaid
sequenceDiagram
  participant W as worker code
  participant WEB as web.ask (REPL)
  participant DDG as DuckDuckGo
  participant J as Jev (direct)
  participant P as pages (parallel)
  W->>WEB: ask(question)
  WEB->>DDG: search(question, 8)
  DDG-->>WEB: title, url, snippet
  WEB->>J: choice "which result answers question" (choose)
  Note over WEB: best first, one page per site, pages + 2 spares
  par up to 4 pages
    WEB->>P: fetch (10s timeout, HTML→text, PDF via pypdf)
    WEB->>J: pick_passages: keyword prefilter to 48, choice, noul on top 3 ≥ .3
  end
  WEB-->>W: {passages: [{title, url, text ≤ 2.5k}], results, unreadable?}
```

## project: edits go through the rule enforcer

```mermaid
sequenceDiagram
  participant W as worker code
  participant PR as project.edit / write
  participant RU as rules.check
  participant J as Jev (direct)
  participant FS as project folder
  W->>PR: edit(path, old, new, rule_ok=None)
  PR->>PR: _path(): must stay inside the project
  PR->>FS: _backup(): first touch copies the original to .project_backups/
  PR->>RU: check(root, rel, old, new, existed)
  Note over RU: rules = bullets of RULES.md / AGENTS.md / CLAUDE.md / .jevh/rules.md<br/>scoped by backticked globs (plain code)
  alt a read-only scoped rule applies
    RU-->>PR: Violation (no Jev call)
  else up to 12 rules in scope
    RU->>J: noul "does change to file break rule?" per rule
    J-->>RU: P(breaks)
  end
  alt P ≥ rule_block 0.8 and no rule_ok
    PR-->>W: raise RuleViolation (rule quoted)
  else rule_ok given
    PR->>PR: record override (reported in final answer)
    PR->>FS: write
  else
    PR->>FS: write
  end
```

`project.changed()` lists the touched files. `final()` sends that list to the gate, which runs
the project's tests and reviews risky diffs against the backups ([07](07-final-gate.md)).

## nango: changes are approved by the user, from inside the tool

`nango.request` (`tools/nango.py:311`) sends every call through Nango's `/proxy` with the
connection's key, so no token reaches a prompt. A method that isn't a read (`is_read`), or any
call with `base_url=`, goes through `_approve` (`tools/nango.py:286`). `_approve` asks through `_ask`
(`tools/nango.py:101`), which calls the REPL's own `_call("ask_user", …)` directly, so the worker's
code can't answer for the user. The options are `Allow`, `Allow all <app> changes this task`, and
`Don't allow`. `tools.nango_writes: deny` refuses all changes, and `allow` skips the question.

### nango setup: the walk-through and what code does for it

A first connection (Nango running, an app registered at the provider, its ID and secret, a sign-in) is
a long task for a small model, so code does every step that doesn't need a person and the model only
orders the steps and talks. `tools/nango_setup.py` is reached as `nango.start()`, `nango.guide()`, …
(a module `__getattr__`, `tools/nango.py:364`). The `nango-setup` skill is the playbook; the tool is
offered before Nango is set up (its description says so: `summary()`, `tools/nango.py:250`), so "connect
my Gmail" reaches it.

```mermaid
flowchart TD
  ST["status()<br/>nango_setup.py:359"] -->|"not running"| SR["start()<br/>nango_setup.py:389"]
  SR --> DK{"Docker up?"}
  DK -- "no, leftover socket files<br/>(Windows)" --> UN["docker_unstick():<br/>ask, then rename the folders<br/>nango_setup.py:238"] --> LA["launch Docker Desktop"]
  DK -- no --> LA --> W1["wait for the engine"]
  DK -- yes --> CU["docker compose up -d<br/>(nango/.env made if missing)"]
  W1 --> CU --> HL["wait for /health"] --> KY{"dashboard open?"}
  KY -- yes --> FK["fetch the secret key<br/>from the dashboard API"]
  KY -- no --> AK["ask_user(secret=True)"]
  FK --> SV["save key + URL in workspace/nango/"]
  AK --> SV
  SV --> GD["guide(app):<br/>steps + links + the exact callback URL<br/>nango_setup.py:488"]
  GD --> HU["the model gives one step per message<br/>open_page(url) opens it in the user's browser"]
  HU --> SU["setup(app):<br/>ID asked, secret asked hidden<br/>nango_setup.py:585"]
  SU --> CW["connect_and_wait(app):<br/>opens the sign-in page, polls<br/>nango_setup.py:670"]
  CW --> TS["test(app): one harmless read"]
```

- **State without a restart.** `start()` saves the secret key and URL to `<workspace>/nango/`
  (`JEVH_NANGO_DIR`, set by `Harness.__init__`); `_key()` / `_base()` (`tools/nango.py:88`, `:97`)
  use them when the environment says nothing, so the harness can use Nango in the same session that
  set it up. The environment wins, and `start()` warns when a different key there would shadow it.
- **Secrets never ride in a transcript.** `ask_user(..., secret=True)` (`repl/server.py:148`) makes
  a `PendingQuestion` with `secret=True` (`orchestrator.py:148`): no option buttons, a hidden input in
  the dashboard (`#input.secret`) and CLI (`getpass`), and the `answered` event carries `"(hidden)"`.
  `setup()` asks for the secret itself and passes it straight to Nango, so the answer never reaches
  the worker's code; `page=browser.read()` finds the ID and secret by regex (`_find_credentials`,
  `nango_setup.py:557`) without returning them, and an error from Nango is scrubbed of both before
  it is raised. A page the worker reads can show a secret too (Google's "OAuth client created"
  dialog came back in `browser.do()`'s result and was echoed into the work log, live 2026-10-02), so
  the REPL cuts unmistakable secret formats out of every cell's output (`scrub_secrets`,
  `repl/server.py:354`): Google client secrets, Slack and GitHub tokens, AWS key ids, Stripe live
  keys, private-key blocks. The code that holds the value still has it. Not covered: a secret in a
  global variable is saved with the REPL checkpoint (`repl_state.pkl`) in the session folder, on
  this machine.
- **`open_page(url)`** only opens this machine's Nango and URLs `guide()` or the tool itself gave
  out (`_offered`); anything else is refused, so injected text can't open a page in the user's browser.
- **Docker on Windows** can fail to start on dead socket files an unclean exit left
  (`remove …engine.sock: The file cannot be accessed by the system`). `_ensure_docker`
  (`nango_setup.py:275`) looks for them before launching, and again when the backend log shows the
  error, and `docker_unstick` renames the folders after the user agrees. Nothing is deleted.
- **The browser helper.** `browser_mode()` (`nango_setup.py:741`) sets `JEVH_BROWSER_HEADED` and
  `JEVH_BROWSER_PROFILE` before the worker's first `browser.goto`, so a provider's console opens in a
  window the user signs in on and stays signed in. The model never types a password. If Google refuses
  an automated sign-in, the skill has it stop and carry on in the user's own browser.
- **The final-answer gate** knows a page opened by `open_page` / `connect_and_wait` / `start` is real
  (`OPENED_FOR_USER`, `verify.py:89`): "I opened it in your browser" is no longer sent back as an
  untested browser claim.

## MCP (`mcp.py`)

`McpHub` starts each configured server on first use (`initialize`, `tools/list`), and the servers'
tools form one catalog keyed `server.tool`. At task setup Jev picks at most 3 of them
(`mcp_rank`, `mcp_fits`), and their signatures go in the prompt. The worker calls
`mcp("server.tool", arg=…)` → callback → `_mcp_call` checks the persona's `mcp` globs →
`McpServer.call` → `tools/call` JSON-RPC → text content.
