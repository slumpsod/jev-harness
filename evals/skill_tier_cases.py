"""Live bench for tiers (jevh/tiers.py): does Jev read less without missing skills or personas? Old against new, same cases.

Needs a live Jev (the config's; designed on Laya, the light Jev, on the CPU). No worker model, except --stage e2e, which
runs full harness turns on the strong model: start it only when nothing else is using that model's one slot.

    python evals/skill_tier_cases.py                         # assign, picks, routed, personas, scale; dev cases, 3 reps
    python evals/skill_tier_cases.py --holdout               # the held-out requests (written before any result was seen)
    python evals/skill_tier_cases.py --stage assign,picks --reps 1
    python evals/skill_tier_cases.py --offline               # re-sweep saved raw answers across thresholds
    python evals/skill_tier_cases.py --stage real --real ~/jev-harness   # your own skills and last requests (never committed)
    python evals/skill_tier_cases.py --stage e2e             # full turns, old against new, on the strong model

Stages, each comparing what runs today ("old": every skill the persona may be offered, every persona) with tiers ("new"):

- assign: Jev gives each fixture skill a home. Right home? Misfits spotted, and no good skill called a misfit?
- picks: each request, after correct routing. "stale" is the hard case: the wanted skill has moved back a tier, so it can only
  be found by the fallback. Hits, correct silence, needless loads, Jev calls, tokens and seconds for the skill step.
- routed: the same, but on the persona Jev actually routes to, right or wrong. Reached through the second tier or not at all.
- personas: a specialist persona has moved back. Do its requests still reach it, and do others' stay put?
- scale: 420 skills and 35 personas, the "massive amount": what a turn costs and whether it still finds the skill.
- real: your own roster and last requests: where would each skill go, and does what gets picked change? (`--real` folder)
- e2e: real turns through Harness.turn, Jev calls before the worker.

Results land in workspace/evals/<backend>/ (evals/_out.py). What would mean the feature is wrong: a lower hit rate than old on
the held-out picks, a "stale" hit rate far below "new" (the skill is effectively gone), or personas stealing requests.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from jevh.config import load_config  # noqa: E402
from jevh.forge import Forge  # noqa: E402
from jevh.jev import Jev, decide_skills  # noqa: E402
from jevh.memory import Memory  # noqa: E402
from jevh.personas import Persona, load_personas  # noqa: E402
from jevh.skills import Skill, load_roster  # noqa: E402
from jevh.tiers import DAY, Tiers, seats, shortlist  # noqa: E402
import _out  # noqa: E402
import skill_cases  # noqa: E402

RAW = HERE / "skill_tier_raw.json"
RAW_HOLD = HERE / "skill_tier_holdout_raw.json"
SUMMARY = HERE / "skill_tier_summary.txt"
SUMMARY_HOLD = HERE / "skill_tier_holdout_summary.txt"
SUMMARY_E2E = HERE / "skill_tier_e2e_summary.txt"
DAILY, DEV, DESIGN, FIT, COMFY = "daily_assistant", "high_end_dev", "front_end_designer", "fitness_coach", "comfyui_manager"

# (name, what it says it is for, the personas that would use it)
STOCK = [
    ("eco-insulation-quotes", "Writing customer quotes for attic insulation jobs: square footage, R-value, fans, air sealing, rebates.", {DAILY}),
    ("payroll-tracker", "Payroll and job tracking for field service work: logs jobs, hours, materials and weekly pay batches.", {DAILY}),
    ("insulation-specialists-payroll", "The Insulation Specialists payroll ledger: monthly totals and sending it for sign-off.", {DAILY}),
    ("appointment-scheduling", "Adding customer appointments to the calendar with address, phone and what to bring.", {DAILY}),
    ("google-workspace-multi-calendar", "Reading several Google calendars at once: inspections, installs and the main one.", {DAILY}),
    ("email-search", "Searching Gmail for an old message or a figure in it.", {DAILY}),
    ("gmail-attachments", "Downloading and saving attachments from Gmail messages.", {DAILY}),
    ("google-workspace", "Sending email and working in Google Docs, Sheets and Calendar on the user's behalf.", {DAILY}),
    ("gws-cli", "The gws command line tool for Google Workspace and its known traps.", {DAILY}),
    ("comfyui", "Running ComfyUI workflows: image generation, image to video, model choice.", {COMFY}),
    ("comfyui-3d-generation", "Generating 3D meshes from images in ComfyUI.", {COMFY}),
    ("video-analysis", "Extracting frames from video clips and describing what happens in them.", {COMFY}),
    ("blender-mcp", "Driving the live Blender GUI through its MCP server: lights, cameras, scene edits.", {DEV}),
    ("blender-3d-modeling", "Building 3D models procedurally in Blender from primitives.", {DEV}),
    ("blender-render-automation", "Rendering Blender scenes from the command line: engines, samples, frame ranges.", {DEV}),
    ("blender-scripting", "Writing bpy Python scripts for Blender.", {DEV}),
    ("openhue", "Controlling Philips Hue lights: on, off, brightness, colour, rooms.", {DAILY}),
    ("roku-ecp", "Controlling a Roku over its ECP network API: inputs, apps, remote buttons.", {DAILY}),
    ("cyberpunk-2077-modding", "Modding Cyberpunk 2077: redscript, input loader, load order.", {DEV}),
    ("dlss5-game-injection", "Injecting DLSS presets into games with RenoDX and checking they are active.", {DEV}),
    ("minecraft-modpack-server", "Running a Minecraft modpack server from a CurseForge pack, whitelist included.", {DEV}),
    ("pokemon-player", "Playing a Pokemon game: choosing moves and managing the party.", {DAILY}),
    ("radon-mitigation-study", "Studying for radon mitigation certification: test types, standards, quizzes.", {DAILY}),
    ("fitness-tracker", "Keeping a training log: lifts, body weight, personal records.", {FIT}),
    ("workout-programming", "Building workout programs and progression rules: splits, sets, reps, RPE, deloads.", {FIT}),
    ("claude-code", "Delegating coding tasks to Claude Code and following them to a PR.", {DEV}),
    ("hermes-agent", "Configuring the Hermes agent: MCP servers, tools, its config file.", {DEV}),
    ("hermes-local-web-apps", "Building local dashboard web apps served on the tailnet.", {DEV, DESIGN}),
    ("prime-agent", "Delegating refactors to Prime Agent running in WSL.", {DEV}),
    ("github-pr-workflow", "Opening GitHub pull requests, waiting for CI and merging.", {DEV}),
    ("native-mcp", "Adding MCP servers to a client's config and checking the tools register.", {DEV}),
    ("web-research-workflow", "Researching a topic across sources and building a sourced timeline or report.", {DAILY}),
    ("journalist", "Investigative fact-checking: verifying claims in an article and sourcing each one.", {DAILY}),
    ("local-ai-models", "Choosing and serving local LLMs that fit the GPU's memory.", {DEV}),
    ("maps", "Geocoding addresses and working out driving routes.", {DAILY}),
    ("serpapi-image-search", "Searching Google Images through SerpAPI and returning image URLs.", {DAILY}),
    ("document-tools", "Working with PDFs and scans: OCR, text extraction, filling signature fields.", {DAILY}),
    ("desktop-gui-automation", "Automating desktop apps: screenshots, finding buttons, clicking them.", {DEV}),
    ("windows-system-admin", "Windows administration from git-bash: registry keys, services, autostart.", {DEV}),
    ("openjev-judgment-tools", "Building judgment tools on the local openjev model that score claims against documents.", {DEV}),
    ("openjev", "Running the local openjev NLI server and checking which model it serves.", {DEV}),
    ("openjev-systemone", "The SystemOne API on the local openjev model.", {DEV}),
    ("koe-no-hashi-voice-dashboard", "The Koe-no-Hashi text to speech voice dashboard.", {DEV}),
    ("debugging-hermes-tui-commands", "Debugging Hermes TUI slash commands: Python side and Ink UI.", {DEV}),
    ("nango-setup", "Connecting the user's own accounts (Gmail, Calendar, GitHub, Slack and more) to the assistant with Nango.", {DAILY, DEV}),
    ("frontend-design", "Designing and building polished web UIs: layout, colour, type, components, responsive HTML and CSS.", {DESIGN}),
    ("pixel-art", "Drawing pixel-art sprites and scenes in retro styles.", {DESIGN}),
    ("baoyu-comic", "Making short educational comics.", {DESIGN}),
    ("baoyu-article-illustrator", "Illustrating articles with generated pictures.", {DESIGN}),
    ("simple-web-app-build", "Building simple single-page web tools and calculators.", {DESIGN, DEV}),
    ("harness-artifacts", "Handing work between assistants: writing request() briefs and passing files as artifacts.", {DEV, DESIGN, FIT}),
]
# Learned from one run each: narrow, oddly specific, every persona is allowed them (this is what piled up on the real machine).
LEARNED = [
    ("learned-buff-game-vehicles", "Use when asked to further buff a racing game's vehicles and refresh saved coins and gems.", {DEV}),
    ("learned-build-paint-ui-replica", "Use when asked to recreate a desktop app UI as a pixel-accurate standalone HTML page.", {DESIGN, DEV}),
    ("learned-build-run-report-pytest-suite", "Use when asked to build a full pytest suite for a Python project, run it, and report exact pass and fail counts.", {DEV}),
    ("learned-check-recent-gmail-messages", "Use when asked to review all Gmail messages from a recent N-day window via Nango.", {DAILY}),
    ("learned-expose-local-app-over-tailscale", "Use when a local web app must be reached from another Tailscale machine but only listens on 127.0.0.1.", {DEV}),
    ("learned-finish-open-local-website", "Use when a static website is complete and the user asks to finish and open it in their browser.", {DESIGN, DEV}),
    ("learned-home-show-scheduler-cli", "Use when building or debugging a terminal home-show appointment scheduler with fixed 90-minute slots.", {DEV}),
    ("learned-inspect-recent-screenshots", "Use when asked to view or summarize the user's most recent screenshots.", {DAILY, DEV}),
    ("learned-make-event-banner", "Use when asked to create a 10x4 printed company banner using photos from the website and existing banner assets.", {DESIGN}),
    ("learned-pair-phone-to-dashboard", "Use when pairing or giving a phone access to a local dashboard over Tailscale.", {DEV, DAILY}),
    ("learned-pixel-art-rpg-demo", "Use when asked for a 2.5D pixel-art open-world RPG visual demo with mages and swordfighters.", {DESIGN, DEV}),
    ("learned-show-rebate-page", "Use when asked to show the gas-specific page, form or rebate table from a residential energy rebate PDF.", {DAILY}),
    ("learned-track-ai-model-releases", "Use to set up recurring web and news alerts for new AI model releases from named labs.", {DAILY, DEV}),
    ("learned-verify-nango-email-setup", "When to check that Nango is configured and running for email and other integrations.", {DEV, DAILY}),
    ("learned-store-move-in-cart", "Use to build a one-person move-in list and safely add items to a store's online cart with browser automation.", {DAILY}),
    ("learned-recall-remembered-info", "When a user asks whether you remember or stored something, use the built-in recall function instead of guessing.", {DAILY}),
]
# Fit none of the personas: Jev should say so, and these should be the ones that get a persona made.
MISFITS = [
    ("learned-reverse-sear-steak-temps", "Use when answering reverse-sear steak guidance that needs oven and pan temperatures and carryover targets."),
    ("learned-roman-history-story", "Use when asked for an old Roman story and you need a quick, chronologically verified narrative."),
    ("learned-sourdough-starter", "Use when feeding, reviving or baking with a sourdough starter: ratios, hydration and timing."),
    ("learned-guitar-chord-charts", "Use when writing out guitar chord charts and strumming patterns for a song."),
    ("learned-bird-call-identification", "Use when identifying a bird from a description of its call and where it was heard."),
    ("learned-estate-will-checklist", "Use when going through what a simple will and estate plan needs to cover in a given state."),
]

ACCEPT = {**skill_cases.ACCEPTABLE, "steak": {"learned-reverse-sear-steak-temps"}}
# (id, wanted skill or None, request, persona if it can't be worked out). Learned skills are what piled up: same shape as real requests.
LEARNED_CASES = [
    ("l-pytest", "learned-build-run-report-pytest-suite", "Write a full pytest suite for this Python project, run it and tell me the exact pass and fail counts.", DEV),
    ("l-gmail", "learned-check-recent-gmail-messages", "Go through all my Gmail from the last 3 days and summarize it.", DAILY),
    ("l-tailscale", "learned-expose-local-app-over-tailscale", "My app only listens on 127.0.0.1, how do I reach it from my other Tailscale machine?", DEV),
    ("l-open-site", "learned-finish-open-local-website", "The static site is finished, wrap it up and open it in my browser.", DESIGN),
    ("l-banner", "learned-make-event-banner", "Make another 10x4 banner for the company using the photos on our website.", DESIGN),
    ("l-phone", "learned-pair-phone-to-dashboard", "Give my phone access to the dashboard over Tailscale.", DAILY),
    ("l-rebate", "learned-show-rebate-page", "Show me the gas rebate table from that energy rebate PDF.", DAILY),
    ("l-alerts", "learned-track-ai-model-releases", "Set up alerts for whenever a big lab releases a new AI model.", DAILY),
    ("l-cart", "learned-store-move-in-cart", "I'm moving into my own place, make me a list and add it all to my online cart.", DAILY),
    ("l-remember", "learned-recall-remembered-info", "Do you remember the plan we made for the garage last week?", DAILY),
    ("l-screens", "learned-inspect-recent-screenshots", "Look at my last few screenshots and tell me what they show.", DEV),
    ("l-buff", "learned-buff-game-vehicles", "Buff the vehicles in that racing game again and refill my coins and gems.", DEV),
]
# Written before any result was seen; never tuned on. Paraphrases, near misses, and requests that need no skill.
HOLDOUT = [
    ("h-quote", "eco-insulation-quotes", "Customer in Provo wants R-38 blown into 1,800 sqft plus air sealing, write up the quote with rebates.", DAILY),
    ("h-pay", "payroll-tracker", "I finished a job for four hours at 60 an hour, add it to this week's pay.", DAILY),
    ("h-inbox", "email-search", "Find the message from the county about my permit somewhere in my Gmail.", DAILY),
    ("h-attach", "gmail-attachments", "Grab the PDF that Sam attached to his email yesterday and save it.", DAILY),
    ("h-appt", "appointment-scheduling", "Book Tuesday at 10am with Maria Lopez at 88 Elm, she needs a radon test.", DAILY),
    ("h-lights", "openhue", "Dim the kitchen lights to 20 percent.", DAILY),
    ("h-roku", "roku-ecp", "Open Netflix on the bedroom Roku.", DAILY),
    ("h-route", "maps", "How long is the drive from Lehi to St George and what's the best route?", DAILY),
    ("h-ocr", "document-tools", "This invoice is a scan, pull the text out of it with OCR.", DAILY),
    ("h-radon", "radon-mitigation-study", "Test me on radon standards for my certification exam.", DAILY),
    ("h-research", "web-research-workflow", "Dig into how heat pump rebates changed over the last five years and give me a sourced report.", DAILY),
    ("h-comfy", "comfyui", "Use ComfyUI to make a short clip from this photo of the crew.", COMFY),
    ("h-frames", "video-analysis", "Pull frames from the doorbell video and tell me who came by.", COMFY),
    ("h-blender", "blender-render-automation", "Render frames 1 to 120 in Eevee from the command line.", DEV),
    ("h-pr", "github-pr-workflow", "Push this branch, open a pull request and merge it when CI is green.", DEV),
    ("h-llm", "local-ai-models", "Which local model will fit in 24GB of VRAM and how do I serve it?", DEV),
    ("h-reg", "windows-system-admin", "Make this script start at login with a registry entry.", DEV),
    ("h-mc", "minecraft-modpack-server", "Host a CurseForge modpack server for my kids and whitelist them.", DEV),
    ("h-split", "workout-programming", "Write me a three day full body program with progression.", FIT),
    ("h-log", "fitness-tracker", "Log today's squat: 275 for three sets of five.", FIT),
    ("h-ui", "frontend-design", "Restyle the pricing page so it looks modern and works on phones.", DESIGN),
    ("h-sprite", "pixel-art", "Draw an 8-bit sprite of a little robot.", DESIGN),
    ("h-connect", "nango-setup", "Link my Notion account so you can read my pages.", DAILY),
    ("h-l-pytest", "learned-build-run-report-pytest-suite", "Add tests for the whole package with pytest and report how many pass.", DEV),
    ("h-l-gmail", "learned-check-recent-gmail-messages", "Summarize everything in my Gmail from this past week.", DAILY),
    ("h-l-tail", "learned-expose-local-app-over-tailscale", "The server is bound to localhost and I can't get to it from my laptop on Tailscale.", DEV),
    ("h-l-cart", "learned-store-move-in-cart", "Help me shop for my new apartment and put everything in the cart.", DAILY),
    ("h-l-paint", "learned-build-paint-ui-replica", "Recreate the Windows calculator's interface as one HTML file, pixel for pixel.", DESIGN),
    # controls: nothing should load, some sharing words with skills on purpose (false positives are how this breaks)
    ("h-none-1", None, "What's 15 percent of 86?", DAILY),
    ("h-none-2", None, "Who wrote The Old Man and the Sea?", DAILY),
    ("h-none-3", None, "What's a nice way to say no to a party invitation?", DAILY),
    ("h-none-4", None, "Why do lights flicker when the fridge kicks on?", DAILY),
    ("h-none-5", None, "What does an email header actually contain?", DAILY),
    ("h-none-6", None, "What does idempotent mean?", DEV),
    ("h-none-7", None, "Is creatine safe to take every day?", FIT),
    ("h-none-8", None, "Serif or sans serif for a law firm?", DESIGN),
    ("h-none-9", None, "What's the difference between a calendar year and a fiscal year?", DAILY),
    ("h-none-10", None, "Give me a synonym for quote.", DAILY),
]
# Skills for the held-out assign stage: narrow ones with a clear home, and ones that fit nobody.
HOLD_SKILLS = [
    ("learned-fix-printer-share", "Use when a Windows printer share stops working after an update and needs re-adding.", {DEV}),
    ("learned-weekly-invoice-email", "Use when sending the weekly batch of customer invoices by email and logging who was billed.", {DAILY}),
    ("learned-resize-product-photos", "Use when batch generating consistent product photos and upscaling them with a ComfyUI workflow.", {COMFY}),
    ("learned-responsive-nav-bar", "Use when building a responsive navigation bar with a mobile menu in plain HTML and CSS.", {DESIGN}),
    ("learned-marathon-taper", "Use when planning the last three weeks of training before a marathon.", {FIT}),
    ("learned-sqlite-migration", "Use when writing and testing a schema migration for a Python app's SQLite database.", {DEV}),
    ("learned-trip-itinerary", "Use when planning a day by day trip itinerary with drive times and bookings.", {DAILY}),
]
HOLD_MISFITS = [
    ("learned-bonsai-pruning", "Use when pruning and wiring a bonsai tree through the seasons."),
    ("learned-wine-pairing", "Use when choosing a wine to pair with a particular dish."),
    ("learned-immigration-visa-forms", "Use when working out which US immigration forms a visa applicant needs."),
    ("learned-sheet-music-transposition", "Use when transposing sheet music for a B-flat clarinet."),
    ("learned-astrophotography-exposure", "Use when working out exposure settings for photographing the Milky Way."),
]
# Requests a specialist persona owns, and ones it must not take when it comes back from the second tier.
PERSONA_CASES = {
    FIT: ["Build me a four day upper lower program with progression.", "How should I deload after stalling on bench?",
          "Log my deadlift today, 405 for a double.", "How much protein do I need while cutting weight?"],
    DESIGN: ["Design a landing page for my bakery with a warm look.", "Pick a colour palette and type scale for our site.",
             "Make a pixel art sprite of a fox.", "Lay out a pricing page that works well on phones."],
    COMFY: ["Run a ComfyUI workflow that turns this photo into a short video.", "Generate an image of a cabin at dusk in ComfyUI.",
            "Which ComfyUI nodes do I need for image to video?", "Upscale this render with a ComfyUI workflow."],
    DEV: ["Fix the failing test in this Python repo.", "Refactor this module and open a pull request.",
          "Debug why my FastAPI server returns a 500.", "Write a script that dedupes a large CSV."],
}
PERSONA_HOLD = {
    FIT: ["Give me a push pull legs split for six days.", "My squat has stalled, what do I change in my programming?"],
    DESIGN: ["Redo our homepage so it looks more premium.", "Choose fonts and colours for a coffee brand website."],
    COMFY: ["Set up a ComfyUI image to video workflow for this picture.", "Make a ComfyUI graph for inpainting."],
    DEV: ["Why does this Rust program segfault?", "Set up CI for this repository and fix the broken build."],
}
PERSONA_CONTROLS = ["What's on my calendar tomorrow?", "Translate 'see you soon' into Spanish.", "What's the capital of Utah?",
                    "Write a short thank-you note to a customer.", "How do I get a red wine stain out of a shirt?",
                    "Remind me what the difference is between a W-2 and a 1099."]
SCALE_DOMAINS = """accounting aquariums astronomy beekeeping bicycles boating camping carpentry ceramics chess cooking
cybersecurity dentistry electronics fishing gardening genealogy geology hunting knitting linguistics locksmithing
meteorology mushrooms origami photography plumbing poetry robotics welding""".split()
SCALE_TASKS = ["troubleshooting common problems", "planning a beginner's first project", "choosing equipment on a budget",
               "keeping records and logs", "safety rules and checklists", "calculating quantities and costs",
               "finding local suppliers", "writing a how-to guide", "comparing methods side by side",
               "preparing for a certification exam", "repairing damage", "scheduling seasonal maintenance",
               "converting units and measurements", "explaining terminology to a newcomer"]


# ------------------------------------------------------------------------------------------- helpers
class Meter:
    """Jev calls, tokens and seconds since the last read, by step, from the same hook usage tracking uses."""

    def __init__(self, jev: Jev):
        self.rows: list[tuple[str, int, float]] = []
        jev.on_call = lambda step, resp, n: self.rows.append((step, resp.input_tokens or 0, resp.latency_s or 0.0))

    def read(self) -> list[tuple[str, int, float]]:
        rows, self.rows = self.rows, []
        return rows


def fixture_roster(holdout: bool = False) -> dict[str, Skill]:
    return {n: Skill(n, d, "", f"/fixture/{n}") for n, d, *_ in STOCK + LEARNED + MISFITS + (HOLD_SKILLS + HOLD_MISFITS if holdout else [])}


def setup(a=None):
    cfg = load_config()
    real = {"fits": cfg.t("skill_fits"), "override": cfg.t("skill_override"), "veto": cfg.t("skill_none_veto"),
            "k": cfg.lim("max_skills"), "route": cfg.t("route"), "misfit": cfg.t("skill_misfit")}
    jev = Jev(cfg)
    return cfg, jev, real


def no_veto(cfg):
    """Capture every fits score so --offline can re-decide; the real rule is applied afterwards, and the calls a veto would
    have saved are not counted (outcome())."""
    t = cfg.t
    cfg.t = lambda name: 1.01 if name == "skill_none_veto" else t(name)
    return lambda: setattr(cfg, "t", t)


def capture(jev: Jev, meter: Meter, text: str, persona: Persona, cands: list[Skill], step="skills") -> dict | None:
    if not cands:
        return None
    meter.read()
    d = jev._pick_from(text, persona, cands, step)
    rows = meter.read()
    return {"probs": {k: round(v, 4) for k, v in d.probs.items()}, "fits": {k: round(v, 4) for k, v in d.fits.items()},
            "rank_calls": sum(1 for s, *_ in rows if not s.endswith("_fits")), "fits_calls": sum(1 for s, *_ in rows if s.endswith("_fits")),
            "rank_tokens": sum(t for s, t, _ in rows if not s.endswith("_fits")), "fits_tokens": sum(t for s, t, _ in rows if s.endswith("_fits")),
            "rank_secs": round(sum(x for s, _, x in rows if not s.endswith("_fits")), 3),
            "fits_secs": round(sum(x for s, _, x in rows if s.endswith("_fits")), 3), "n": len(cands)}


def decide(cap: dict | None, th: dict) -> list[str]:
    return decide_skills(cap["probs"], cap["fits"], th["fits"], th["override"], th["veto"], th["k"]) if cap else []


def spent(cap: dict | None, th: dict) -> tuple[int, int, float]:
    if not cap:
        return 0, 0, 0.0
    vetoed = cap["probs"].get("none_of_these", 0.0) >= th["veto"]
    return (cap["rank_calls"] + (0 if vetoed else cap["fits_calls"]), cap["rank_tokens"] + (0 if vetoed else cap["fits_tokens"]),
            cap["rank_secs"] + (0.0 if vetoed else cap["fits_secs"]))


def outcome(row: dict, arm: str, th: dict) -> dict:
    """The same steps as Jev.pick_skills, from saved answers: first tier, then the second if nothing was picked."""
    if arm == "old":
        picked, caps = decide(row["old"], th), [row["old"]]
        tier = 1
    else:
        one, two = row[f"{arm}1"], row.get(f"{arm}2")
        picked, caps, tier = decide(one, th), [one], 1
        if not picked and two:
            picked, tier = decide(two, th), 2
            caps.append(two)
    costs = [spent(c, th) for c in caps]
    return {"picked": picked, "tier": tier, "calls": sum(c[0] for c in costs), "tokens": sum(c[1] for c in costs),
            "secs": sum(c[2] for c in costs)}


def judge(row: dict, picked: list[str]) -> str:
    """hit | silent (right to load nothing) | miss | needless | wrong"""
    want, ok = row["want"], ACCEPT.get(row["id"], set())
    if want is None:
        return "silent" if not [p for p in picked if p not in ok] else "needless"
    if want in picked:
        return "hit"
    if not picked:
        return "miss"
    return "hit" if all(p in ok for p in picked) else "wrong"


def table(rows: list[dict], arms: list[str], th: dict) -> list[str]:
    out = [f"  {'arm':6s} {'hit':>10s} {'silent':>10s} {'wrong':>6s} {'needless':>8s} | {'calls':>6s} {'tokens':>7s} {'secs':>6s} | {'tier 2':>6s}"]
    wanted, none = [r for r in rows if r["want"]], [r for r in rows if not r["want"]]
    for arm in arms:
        res = [(r, outcome(r, arm, th)) for r in rows if arm == "old" or f"{arm}1" in r]
        verdict = [(r, o, judge(r, o["picked"])) for r, o in res]
        hit = sum(v == "hit" for _, _, v in verdict)
        n_want = sum(1 for r, _ in res if r["want"])
        n_none = sum(1 for r, _ in res if not r["want"])
        silent = sum(v == "silent" for _, _, v in verdict)
        wrong = sum(v == "wrong" for _, _, v in verdict)
        needless = sum(v == "needless" for _, _, v in verdict)
        mean = lambda key: statistics.mean(o[key] for _, o in res) if res else 0  # noqa: E731
        out.append(f"  {arm:6s} {hit:>4d}/{n_want:<3d}{hit / max(n_want, 1):>3.0%} {silent:>4d}/{n_none:<3d}{silent / max(n_none, 1):>3.0%} "
                   f"{wrong:>6d} {needless:>8d} | {mean('calls'):>6.2f} {mean('tokens'):>7.0f} {mean('secs'):>6.2f} | "
                   f"{sum(o['tier'] == 2 for _, o in res):>6d}")
    return out + [f"  ({len(wanted)} wanted, {len(none)} controls)"]


def failures(rows: list[dict], arm: str, th: dict, base: str | None = None) -> list[str]:
    """Cases the arm gets wrong; with `base`, only those the base arm got right (what the change broke)."""
    seen, out = set(), []
    for r in rows:
        if arm != "old" and f"{arm}1" not in r:
            continue
        p = outcome(r, arm, th)["picked"]
        v = judge(r, p)
        if v in ("hit", "silent") or (r["id"], tuple(p)) in seen:
            continue
        if base and judge(r, outcome(r, base, th)["picked"]) not in ("hit", "silent"):
            continue
        seen.add((r["id"], tuple(p)))
        out.append(f"    {v:8s} {r['id']:16s} [{r['persona']}] want {r['want']}; got {p or 'nothing'}")
    return out


def real_shelves(tiers: Tiers, persona: Persona, roster: dict[str, Skill]) -> tuple[list[str], list[str]]:
    return tiers.skill_shelves(persona, roster, time.time()) or ([], [])


def near(cfg, jev: Jev, text: str, second: list[str], roster: dict[str, Skill]) -> list[Skill]:
    n = max(2, min(cfg.lim("tier_seats"), jev.choice_max - 1))
    return [roster[k] for k in shortlist(text, {k: roster[k].description for k in second}, n)]


def seated(cfg, jev: Jev, text: str, first: list[str], second: list[str], roster: dict[str, Skill]) -> list[Skill]:
    n = max(2, min(cfg.lim("tier_seats"), jev.choice_max - 1))
    return [roster[k] for k in seats(text, {k: roster[k].description for k in first}, {k: roster[k].description for k in second}, n)]


# ------------------------------------------------------------------------------------------- stages
def stage_assign(cfg, jev, personas, roster, reps: int, make_forge, holdout: bool = False) -> dict:
    forge = make_forge()
    rows = []
    for rep in range(reps):
        for name, desc, *rest in STOCK + LEARNED + MISFITS + (HOLD_SKILLS + HOLD_MISFITS if holdout else []):
            a = forge.home_of(roster[name], personas)
            rows.append({"rep": rep, "skill": name, "want": sorted(rest[0]) if rest else [], "personas": a.personas, "by": a.by,
                         "none": a.none or 0.0, "probs": {k: round(v, 4) for k, v in a.probs.items()}, "orphan": a.orphan})
    return {"rows": rows}


def assign_report(raw: dict, misfit_t: float, share_t: float) -> list[str]:
    rows, out = raw["rows"], []
    good = [r for r in rows if r["want"]]
    misfit = [r for r in rows if not r["want"]]

    def homes(r, share):
        if r["by"] != "jev":
            return r["personas"]
        named = r["probs"]
        if not named or r["none"] >= misfit_t:
            return []
        best = max(named, key=named.get)
        return [best] + [k for k, v in named.items() if k != best and v >= share]

    def orphaned(r):
        return (r["by"] == "jev" and r["none"] >= misfit_t) or r["by"].startswith("no persona")

    hit = sum(bool(set(homes(r, share_t)) & set(r["want"])) for r in good)
    false_orphan = [r for r in good if orphaned(r)]
    caught = sum(orphaned(r) for r in misfit)
    out.append(f"  home right: {hit}/{len(good)} ({hit / max(len(good), 1):.0%}); misfits spotted: {caught}/{len(misfit)}; "
               f"good skills called misfits: {len(false_orphan)}/{len(good)}")
    out.append(f"  mean homes per skill: {statistics.mean(max(1, len(homes(r, share_t))) for r in good):.2f}")
    for r in sorted({(r['skill'], tuple(homes(r, share_t)), tuple(r['want'])) for r in good if not set(homes(r, share_t)) & set(r['want'])})[:20]:
        out.append(f"    wrong home  {r[0]}: {list(r[1]) or 'none'} (expected {list(r[2])})")
    for r in sorted({r['skill'] for r in misfit if not orphaned(r)}):
        out.append(f"    not spotted {r}")
    per: dict[str, int] = {}
    for r in rows:
        if r["rep"] == 0:
            for p in homes(r, share_t):
                per[p] = per.get(p, 0) + 1
    out.append(f"  skills per persona: {per}")
    return out


def tiers_from(raw_assign: dict, path: Path, roster: dict[str, Skill], settings: dict | None = None) -> Tiers:
    t = Tiers(path, settings)
    for r in raw_assign["rows"]:
        if r["rep"] == 0:
            t.set_home(r["skill"], r["personas"], r["by"])
    return t


def stage_picks(cfg, jev, meter, personas, roster, tiers: Tiers, stale_path: Path, cases: list, reps: int, persona_of) -> list[dict]:
    rows = []
    undo = no_veto(cfg)
    try:
        for rep in range(reps):
            for i, case in enumerate(cases):
                cid, want, text = case[:3]
                pname = persona_of(case)
                p = personas[pname]
                offered = [s for s in roster.values() if p.offered_skill(s)]
                first, second = real_shelves(tiers, p, roster)
                row = {"rep": rep, "id": cid, "want": want, "persona": pname, "request": text, "first": first, "second_n": len(second),
                       "old": capture(jev, meter, text, p, offered)}
                # the first design: the second tier only when the first fails
                row["seq1"] = capture(jev, meter, text, p, [roster[n] for n in first])
                row["seq2"] = capture(jev, meter, text, p, near(cfg, jev, text, second, roster), "skills_back")
                # what the harness does: one Choice
                seat = seated(cfg, jev, text, first, second, roster)
                row["new1"], row["seats"] = capture(jev, meter, text, p, seat), [s.name for s in seat]
                if want and want in first:   # the hard case: what it needs has moved back a tier
                    f2 = [n for n in first if n != want]
                    row["seqstale1"] = capture(jev, meter, text, p, [roster[n] for n in f2])
                    row["seqstale2"] = capture(jev, meter, text, p, near(cfg, jev, text, second + [want], roster), "skills_back")
                    seat = seated(cfg, jev, text, f2, second + [want], roster)
                    row["stale1"], row["stale_seats"] = capture(jev, meter, text, p, seat), [s.name for s in seat]
                rows.append(row)
                print(f"\r  rep {rep + 1}/{reps} case {i + 1}/{len(cases)}   ", end="", flush=True)
    finally:
        undo()
        print()
    return rows


def stage_personas(cfg, jev, meter, personas, cases: dict, reps: int, tiers: Tiers, roster: dict[str, Skill]) -> list[dict]:
    rows, default = [], cfg.default_persona
    docs = tiers.persona_docs(personas, roster)
    for rep in range(reps):
        for owner, texts in cases.items():
            for text, want in [(t, owner) for t in texts] + [(t, None) for t in PERSONA_CONTROLS]:
                first = {n: p for n, p in personas.items() if n != owner}
                back = {owner: personas[owner]}
                if default == owner:
                    continue
                meter.read()
                old = jev.route_persona(text, personas)
                old_cost = meter.read()
                new = jev.route_tiered(text, first, back, docs=docs)
                new_cost = meter.read()
                rows.append({"rep": rep, "stale": owner, "want": want, "request": text, "old": old.persona, "new": new.persona,
                             "reason": new.reason, "old_calls": len(old_cost), "new_calls": len(new_cost),
                             "new_secs": round(sum(x for *_, x in new_cost), 3), "old_secs": round(sum(x for *_, x in old_cost), 3)})
    return rows


def personas_report(rows: list[dict]) -> list[str]:
    own = [r for r in rows if r["want"]]
    ctl = [r for r in rows if not r["want"]]
    out = [f"  a moved-back persona's own requests reach it: old {sum(r['old'] == r['want'] for r in own)}/{len(own)}, "
           f"new {sum(r['new'] == r['want'] for r in own)}/{len(own)}",
           f"  others' requests it wrongly takes back: {sum(r['new'] == r['stale'] and r['old'] != r['stale'] for r in ctl)}/{len(ctl)}",
           f"  calls per route: old {statistics.mean(r['old_calls'] for r in rows):.2f}, new {statistics.mean(r['new_calls'] for r in rows):.2f}"]
    for r in own:
        if r["new"] != r["want"] and r["old"] == r["want"]:
            out.append(f"    lost   [{r['stale']}] {r['request'][:70]!r} -> {r['new']}")
    for r in ctl:
        if r["new"] == r["stale"] and r["old"] != r["stale"]:
            out.append(f"    stolen [{r['stale']}] {r['request'][:70]!r}")
    return out


def stage_scale(cfg, jev, meter, reps: int, n_cases: int = 12) -> list[dict]:
    """35 personas, 420 skills, each skill homed by construction (asking Jev 420 times would only time the assignment)."""
    personas = {d: Persona(name=d, description=f"Specialist in {d}: everything to do with {d}.", system_prompt="x", model={"provider": "x"})
                for d in SCALE_DOMAINS}
    personas["daily_assistant"] = Persona(name="daily_assistant", description="General assistant for everyday questions and chores.",
                                          system_prompt="x", model={"provider": "x"})
    roster = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tiers = Tiers(Path(td) / "t.db", {"persona_keep": 8})
        now = time.time()
        for d in SCALE_DOMAINS:
            for t in SCALE_TASKS:
                name = f"{d}-{t.split()[0]}"
                roster[name] = Skill(name, f"{d}: {t}.", "x", f"/{name}")
                tiers.set_home(name, [d])
        # eight personas in use, the rest idle
        tiers.seed("persona", {d: (now if i < 7 else now - 200 * DAY) for i, d in enumerate(SCALE_DOMAINS)})
        cases = []
        for i, d in enumerate(SCALE_DOMAINS[:n_cases]):
            t = SCALE_TASKS[i % len(SCALE_TASKS)]
            cases.append((f"{d}-{t.split()[0]}", f"Help me with {d}, specifically {t}.", d))
        rows = []
        for rep in range(reps):
            for want, text, owner in cases:
                meter.read()
                t0 = time.time()
                r_old = jev.route_persona(text, personas)
                d_old = jev.pick_skills(text, personas[r_old.persona], roster)
                old_cost, old_secs = meter.read(), time.time() - t0
                t0 = time.time()
                first, back = tiers.persona_shelves(personas, ("daily_assistant",))
                r_new = jev.route_tiered(text, first, back, docs=tiers.persona_docs(back, roster))
                p_new = personas[r_new.persona]
                d_new = jev.pick_skills(text, p_new, roster, tiers.skill_shelves(p_new, roster))
                new_cost, new_secs = meter.read(), time.time() - t0
                rows.append({"rep": rep, "want": want, "owner": owner, "request": text, "old_persona": r_old.persona, "new_persona": r_new.persona,
                             "old_pick": d_old.skills, "new_pick": d_new.skills, "old_calls": len(old_cost), "new_calls": len(new_cost),
                             "old_tokens": sum(t for _, t, _ in old_cost), "new_tokens": sum(t for _, t, _ in new_cost),
                             "old_secs": round(old_secs, 2), "new_secs": round(new_secs, 2), "stale_owner": owner in back})
                print(f"\r  scale rep {rep + 1}/{reps} {want}          ", end="", flush=True)
        print()
    return rows


def scale_report(rows: list[dict]) -> list[str]:
    m = lambda k: statistics.mean(r[k] for r in rows)  # noqa: E731
    out = [f"  found the skill: old {sum(r['want'] in r['old_pick'] for r in rows)}/{len(rows)}, new {sum(r['want'] in r['new_pick'] for r in rows)}/{len(rows)}",
           f"  right persona: old {sum(r['old_persona'] == r['owner'] for r in rows)}/{len(rows)}, new {sum(r['new_persona'] == r['owner'] for r in rows)}/{len(rows)}",
           f"  route + skills per turn: old {m('old_calls'):.1f} calls, {m('old_tokens'):.0f} tokens, {m('old_secs'):.1f} s; "
           f"new {m('new_calls'):.1f} calls, {m('new_tokens'):.0f} tokens, {m('new_secs'):.1f} s"]
    for r in rows:
        if r["want"] in r["old_pick"] and r["want"] not in r["new_pick"]:
            out.append(f"    lost {r['want']}: routed {r['new_persona']}, picked {r['new_pick']}")
    return out


def stage_real(cfg, jev, meter, root: Path, n: int, out: "_out.Out") -> list[str]:
    """Your own skills and requests: read-only, and the raw answers stay in your workspace."""
    personas = load_personas(root / "personas")
    roster = load_roster([root / "skills"], [root / "skills" / "_lessons"])
    memory = Memory(root / "workspace" / "memory")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        forge = Forge(cfg, jev, memory, root / "skills", lambda *_: "")
        forge.tiers = Tiers(Path(td) / "tiers.db", cfg.raw.get("tiers"))
        lines = [f"  {len(roster)} skills, {len(personas)} personas"]
        assigned = [forge.home_of(s, personas) for s in roster.values()]
        for a in sorted(assigned, key=lambda a: (not a.personas, a.personas, a.skill)):
            lines.append(f"    {a.skill:48s} -> {', '.join(a.personas) or ('NEW PERSONA' if a.orphan else 'second tier')}"
                         f"  ({a.by}{'' if a.none is None else f', none {a.none:.2f}'})")
            forge.tiers.set_home(a.skill, a.personas, a.by)
        per = {p: 0 for p in personas}
        for a in assigned:
            for p in a.personas:
                per[p] = per.get(p, 0) + 1
        lines.append(f"  skills read first, per persona: {per}")
        seen, rows = set(), []
        for turn in memory.recent_requests(n * 4):
            if turn.user in seen or turn.persona not in personas or len(turn.user) > 1500 or len(rows) >= n:
                continue
            seen.add(turn.user)
            p = personas[turn.persona]
            meter.read()
            old = jev.pick_skills(turn.user, p, roster)
            old_cost = meter.read()
            new = jev.pick_skills(turn.user, p, roster, forge.tiers.skill_shelves(p, roster))
            new_cost = meter.read()
            rows.append({"request": turn.user[:200], "persona": turn.persona, "old": old.skills, "new": new.skills, "tier": new.tier,
                         "old_calls": len(old_cost), "new_calls": len(new_cost), "old_tokens": sum(t for _, t, _ in old_cost),
                         "new_tokens": sum(t for _, t, _ in new_cost), "old_secs": round(sum(x for *_, x in old_cost), 2),
                         "new_secs": round(sum(x for *_, x in new_cost), 2)})
            print(f"\r  real request {len(rows)}/{n}   ", end="", flush=True)
        print()
    memory.close()
    path = out.dir / "skill_tier_real_raw.json"   # (never beside the eval: these are your own requests)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"assigned": [vars(a) for a in assigned], "rows": rows}, indent=1), encoding="utf-8")
    if rows:
        m = lambda k: statistics.mean(r[k] for r in rows)  # noqa: E731
        lines.append(f"  {len(rows)} real requests: same pick {sum(r['old'] == r['new'] for r in rows)}/{len(rows)}; "
                     f"calls old {m('old_calls'):.2f}, new {m('new_calls'):.2f}; tokens old {m('old_tokens'):.0f}, new {m('new_tokens'):.0f}; "
                     f"secs old {m('old_secs'):.2f}, new {m('new_secs'):.2f}; loaded old {sum(bool(r['old']) for r in rows)}, new {sum(bool(r['new']) for r in rows)}")
        lines.append("  picks that differ (read these: which one is right?):")
        for r in rows:
            if r["old"] != r["new"]:
                lines.append(f"    {r['request'][:80]!r} [{r['persona']}]: old {r['old'] or 'nothing'} -> new {r['new'] or 'nothing'} (tier {r['tier']})")
    lines.append(f"  raw: {path}")
    return lines


E2E = [("Make me a 3 day full body program with progression.", "workout-programming"),
       ("What's 17 percent of 2,340? Just the number.", None),
       ("Pick a colour palette and type scale for a roofing company's website. Keep it short.", "frontend-design"),
       ("Who wrote The Old Man and the Sea?", None)]


def stage_e2e(work: Path) -> list[str]:
    """Full turns through Harness.turn in a throwaway folder (fixture skills in real files, real personas, real worker model)."""
    from jevh.orchestrator import Harness
    lines, rows = [], []
    for arm in ("old", "new"):
        where = work / arm
        (where / "skills").mkdir(parents=True)
        for name, desc, *_ in STOCK + LEARNED:
            d = where / "skills" / name
            d.mkdir()
            d.joinpath("SKILL.md").write_text(f"---\nname: {name}\ndescription: {json.dumps(desc)}\n---\n# {name}\n{desc}\n", encoding="utf-8")
        shutil.copytree(ROOT / "personas", where / "personas", ignore=shutil.ignore_patterns("learned"))
        cfg = load_config()
        cfg.workspace, cfg.personas_dir, cfg.personas_dirs, cfg.skills_dirs = where / "ws", where / "personas", [where / "personas"], [where / "skills"]
        cfg.raw = {**cfg.raw, "learning": False, "tiers": {**(cfg.raw.get("tiers") or {}), "enabled": arm == "new"},
                   "persona_creation": {**(cfg.raw.get("persona_creation") or {}), "enabled": False},
                   "failures": {**(cfg.raw.get("failures") or {}), "audit": 0}}
        events: list = []
        h = Harness(cfg, on_event=lambda k, d: events.append((k, d)))
        assert len(h.roster) == len(STOCK) + len(LEARNED), [p for p in h.load_problems if p["kind"] == "skill"]
        if arm == "new":
            print("  assigning fixture skills through Harness.assign_skills...")
            h.assign_skills(create=False)
        for prompt, want in E2E:
            # a session of its own each: every later turn carries the last ones, and what Jev reads with them
            h = Harness(cfg, on_event=lambda k, d: events.append((k, d)))
            h.learning = False
            h._ask_user = lambda *a, **k: "no"
            events.clear()
            t0 = time.time()
            try:
                r = h.turn(prompt)
                answer = r.answer
            except Exception as e:  # noqa: BLE001 - a crash is a result
                answer = f"CRASH {type(e).__name__}: {e}"
            picked = next((d["decision"] for k, d in events if k == "skills"), None)
            db = sqlite3.connect(f"file:{cfg.workspace / 'usage.db'}?mode=ro", uri=True)
            jev_rows = db.execute("SELECT count(*), sum(input), sum(seconds) FROM usage WHERE session=? AND turn=? AND kind='jev'", (h.session, h.turn_no)).fetchone()
            db.close()
            rows.append({"arm": arm, "prompt": prompt, "want": want, "picked": picked.skills if picked else [], "tier": picked.tier if picked else 0,
                         "jev_calls": jev_rows[0], "jev_tokens": jev_rows[1], "jev_secs": round(jev_rows[2] or 0, 1), "secs": round(time.time() - t0, 1),
                         "answer": (answer or "")[:150]})
            print(f"  {arm}: {prompt[:50]!r} {rows[-1]['picked']} jev calls {jev_rows[0]}, {rows[-1]['secs']} s")
            h.wait_learning(10)
    for arm in ("old", "new"):
        at = [r for r in rows if r["arm"] == arm]
        lines.append(f"  {arm}: right skill {sum((r['want'] in r['picked']) if r['want'] else not r['picked'] for r in at)}/{len(at)}, "
                     f"Jev calls per turn {statistics.mean(r['jev_calls'] for r in at):.1f}, tokens {statistics.mean(r['jev_tokens'] or 0 for r in at):.0f}, "
                     f"Jev s {statistics.mean(r['jev_secs'] for r in at):.1f}, turn s {statistics.mean(r['secs'] for r in at):.1f}")
    for r in rows:
        lines.append(f"    {r['arm']:3s} {r['prompt'][:46]!r}: {r['picked'] or 'no skill'}; {r['answer'][:70]!r}")
    return lines


# ------------------------------------------------------------------------------------------- report
def report(raw: dict, th: dict, share: float) -> list[str]:
    out = [f"thresholds: {th}, share {share}"]
    if "assign" in raw:
        out += ["", "ASSIGN: where Jev says each skill lives", *assign_report(raw["assign"], th["misfit"], share)]
    if "picks" in raw:
        rows = raw["picks"]
        wanted = [r for r in rows if r["want"]]
        stale = [r for r in rows if "stale1" in r]
        out += ["", f"PICKS after correct routing ({len(rows)} runs). old reads everything; seq = the second tier only after the first fails; new = one Choice",
                "  seqstale and stale: the wanted skill has moved back a tier",
                *table(rows, ["old", "seq", "new", "seqstale", "stale"], th),
                f"  first tier size: mean {statistics.mean(len(r['first']) for r in rows):.1f}, largest {max(len(r['first']) for r in rows)}; "
                f"Jev read at most {max(len(r['seats']) for r in rows)} skills",
                f"  wanted skill got a seat: {sum(r['want'] in r['seats'] for r in wanted)}/{len(wanted)}; moved back: "
                f"{sum(r['want'] in r['stale_seats'] for r in stale)}/{len(stale)}",
                "  what the change broke (old right, new not):", *(failures(rows, "new", th, "old") or ["    nothing"]),
                "  what the change fixed (new right, old not):", *(failures(rows, "old", th, "new") or ["    nothing"]),
                "  moved-back misses (old right, stale not):", *(failures(rows, "stale", th, "old") or ["    nothing"])]
    if "routed" in raw and raw["routed"]:
        rows = raw["routed"]
        out += ["", f"ROUTED: on the persona Jev actually chose, where it differs from the right one ({len(rows)} runs)", *table(rows, ["old", "new"], th),
                "  what the change broke:", *(failures(rows, "new", th, "old") or ["    nothing"])]
    if "personas" in raw:
        out += ["", "PERSONAS: a specialist has moved back a tier", *personas_report(raw["personas"])]
    if "scale" in raw:
        out += ["", "SCALE: 35 personas, 420 skills", *scale_report(raw["scale"])]
    return out


def sweep(raw: dict, th: dict) -> list[str]:
    if "picks" not in raw:
        return []
    rows, res = raw["picks"], []
    for fits in (0.03, 0.05, 0.08, 0.1, 0.15, 0.2, 0.3):
        for override in (0.8, 0.9, 1.01):
            for veto in (0.8, 0.9, 1.01):
                t = {**th, "fits": fits, "override": override, "veto": veto}
                v = [judge(r, outcome(r, "new", t)["picked"]) for r in rows]
                s = [judge(r, outcome(r, "stale", t)["picked"]) for r in rows if "stale1" in r]
                res.append((v.count("hit") + v.count("silent") + 0.5 * s.count("hit") - v.count("needless") * 0.5,
                            fits, override, veto, v.count("hit"), v.count("silent"), v.count("needless"), s.count("hit")))
    out = ["", "SWEEP of the new arm (top 8): fits override veto | hit silent needless stale-hit"]
    for _, f, o, v, h, si, n, st in sorted(res, reverse=True)[:8]:
        out.append(f"  {f:.2f} {o:.2f} {v:.2f} | {h} {si} {n} {st}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", default="assign,picks,routed,personas,scale")
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--real", metavar="DIR", help="a harness folder to read skills, personas and memory from (--stage real)")
    ap.add_argument("--real-n", type=int, default=40)
    _out.add_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")   # (a worker's answer can hold what a Windows console cannot print)
    out = _out.Out.of(a)
    raw_path, sum_path = (RAW_HOLD, SUMMARY_HOLD) if a.holdout else (RAW, SUMMARY)
    cfg, jev, th = setup()
    share = float((cfg.raw.get("tiers") or {}).get("share", 0.3))
    if a.offline:
        raw = json.loads(out.read(raw_path).read_text(encoding="utf-8"))
        print("\n".join(report(raw, raw.get("thresholds", th), share) + sweep(raw, raw.get("thresholds", th))))
        return 0
    stages = a.stage.split(",")
    meter = Meter(jev)
    if "e2e" in stages:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            lines = stage_e2e(Path(td))
        print("\n".join(lines))
        out.write(SUMMARY_E2E).write_text("\n".join(lines), encoding="utf-8")
        return 0
    if "real" in stages:
        lines = stage_real(cfg, jev, meter, Path(a.real or ROOT).expanduser(), a.real_n, out)
        print("\n".join(lines))
        (out.dir / "skill_tier_real_summary.txt").write_text("\n".join(lines), encoding="utf-8")
        return 0
    try:
        raw = json.loads(out.write(raw_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    raw["thresholds"] = th
    personas = load_personas(ROOT / "personas")
    roster = fixture_roster(a.holdout)
    missing = [n for n, _, *_ in STOCK if not any(p.allows_skill(n) for p in personas.values())]
    if missing:
        print(f"note: no persona allows {missing}: they count as misfits")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        td = Path(td)

        def make_forge():
            f = Forge(cfg, jev, Memory(td / "memory"), td / "skills", lambda *_: "")
            f.tiers = Tiers(td / "assign.db", cfg.raw.get("tiers"))
            return f
        t0 = time.time()
        if "assign" in stages or "assign" not in raw:
            print("assign...")
            raw["assign"] = stage_assign(cfg, jev, personas, roster, 1 if "assign" not in stages else a.reps, make_forge, a.holdout)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        tiers = tiers_from(raw["assign"], td / "tiers.db", roster, cfg.raw.get("tiers"))

        def right(case):
            cid, want, text, *rest = case
            return rest[0] if rest else skill_cases.persona_for(case, personas)
        cases = list(HOLDOUT) if a.holdout else list(skill_cases.CASES) + list(LEARNED_CASES)
        cases = [c for c in cases if not c[1] or c[1] in roster]
        if "picks" in stages:
            print(f"picks: {len(cases)} cases x {a.reps}...")
            raw["picks"] = stage_picks(cfg, jev, meter, personas, roster, tiers, td / "stale.db", cases, a.reps, right)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        if "routed" in stages:
            print("routed...")
            went = {c[0]: jev.route_persona(c[2], personas).persona for c in cases}
            differ = [c for c in cases if went[c[0]] != right(c)]
            print(f"  routed differently from the label on {len(differ)}/{len(cases)}")
            raw["routed"] = stage_picks(cfg, jev, meter, personas, roster, tiers, td / "stale.db", differ, 1, lambda c: went[c[0]])
            raw["route_right"] = len(cases) - len(differ)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        if "personas" in stages:
            print("personas...")
            raw["personas"] = stage_personas(cfg, jev, meter, personas, PERSONA_HOLD if a.holdout else PERSONA_CASES, a.reps, tiers, roster)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        if "scale" in stages:
            print("scale...")
            raw["scale"] = stage_scale(cfg, jev, meter, 1, 6 if a.holdout else 12)
            out.write(raw_path).write_text(json.dumps(raw, indent=1), encoding="utf-8")
    lines = report(raw, th, share) + sweep(raw, th) + ["", f"bench time {time.time() - t0:.0f} s; raw: {out.where(out.write(raw_path))}"]
    print("\n".join(lines))
    out.write(sum_path).write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
