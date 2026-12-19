"""Skill consolidation: the cheap grouping, the merge, the move and the way back - offline, with a scripted
model. The judgement calls themselves are a live-model matter (AGENTS.md): what is proved here is that the machinery
merges what it is told to merge, keeps every command, and can put a merge back."""
import json
from pathlib import Path

from jevh.consolidate import Consolidator, candidates, critical, missing_items, parse_judge, parse_merged
from jevh.skills import Skill, load_roster, parse_skill
from jevh.tiers import Tiers

from conftest import ScriptedLLM

DUP_A = """---
name: learned-claude-session-drive
description: Use when a Claude Code task must be driven through the desktop app instead of the terminal.
draft: true
---
# Claude session drive
## Steps
1. Confirm the app window exists:
   ```python
   ws = [w for w in desktop.windows() if w['app'] == 'claude']
   assert ws, 'Claude app not running'
   ```
2. Screenshot the app as proof:
   ```python
   shot = desktop.screenshot("claude-app.png", window="claude")
   ```

## Pitfalls
- Avoid `ImageGrab.grab()`: it fails with `screen grab failed`.
- The transcript is under ~\\.claude\\projects, found by its `cliSessionId`.

<!-- learned 2026-11-02 from: did you do it through the app? -->
"""

DUP_B = """---
name: learned-claude-session-proof
description: Use when Claude Code work has to be verified through the Claude desktop app.
draft: true
---
# Claude app proof
## Steps
1. Check the app window first:
   ```python
   ws = [w for w in desktop.windows() if w['app'] == 'claude']
   assert ws, 'Claude app not running'
   ```
2. Prove it with the app screenshot:
   ```python
   shot = desktop.screenshot("claude-app.png", window="claude")
   ```

## Lessons from past runs
- Compare prompts after stripping both sides.

<!-- learned 2026-11-05 from: verify it was done through the app -->
"""

UNRELATED = """---
name: learned-blender-logo
description: Use when asked to animate a 3D logo in Blender.
draft: true
---
# Blender logo
## Steps
1. Add a cube and spin it:
   ```python
   bpy.ops.mesh.primitive_cube_add()
   ```

<!-- learned 2026-11-03 from: animate the logo -->
"""


def write_skill(root: Path, text: str) -> Path:
    name = text.split("name: ", 1)[1].split("\n")[0]
    path = root / "learned" / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def workspace(tmp_path, cfg):
    """A skills folder with two near-duplicates and one unrelated skill, plus their usage in tiers.db."""
    root = tmp_path / "skills"
    for text in (DUP_A, DUP_B, UNRELATED):
        write_skill(root, text)
    cfg.skills_dirs = [root]
    tiers = Tiers(cfg.workspace / "tiers.db", cfg.raw.get("tiers"))
    for name in ("learned-claude-session-drive", "learned-claude-session-proof"):
        tiers.set_home(name, ["daily_assistant"])
        tiers.touch("skill", name)
        tiers.touch("skill", name)
    return cfg, tiers


def merged_reply(extra: str = "") -> str:
    return """---
name: learned-claude-desktop-session
description: Use when Claude Code work must be driven or verified through the Claude desktop app.
draft: true
merged_from: [learned-claude-session-drive, learned-claude-session-proof]
---
# Claude desktop session
## Steps
1. Confirm the app window exists before doing app work:
   ```python
   ws = [w for w in desktop.windows() if w['app'] == 'claude']
   assert ws, 'Claude app not running'
   ```
2. Capture app proof with the app-aware screenshot API:
   ```python
   shot = desktop.screenshot("claude-app.png", window="claude")
   ```

## Pitfalls
- Avoid `ImageGrab.grab()`: it fails with `screen grab failed`.
- The transcript is under `~\\.claude\\projects`, found by its `cliSessionId`.

## Lessons from past runs
- Compare prompts after stripping both sides.
""" + extra


def judge_reply(members: list[str]) -> str:
    return json.dumps({"same": [{"members": members, "why": "one job: driving one Claude desktop session"}],
                       "apart": ["learned-blender-logo"]})


def test_the_cheap_grouping_pairs_the_duplicate_and_not_the_unrelated_skill(cfg, tmp_path):
    cfg, tiers = workspace(tmp_path, cfg)
    c = Consolidator(cfg)
    skills = c.considered()
    assert sorted(skills) == ["learned-blender-logo", "learned-claude-session-drive",
                              "learned-claude-session-proof"]           # learned only: the default
    groups = candidates(skills)
    assert groups == [["learned-claude-session-drive", "learned-claude-session-proof"]]
    assert "learned-blender-logo" not in groups[0]


def test_an_unusable_judgement_keeps_everything_apart():
    assert parse_judge("I am not sure", ["a", "b"]) == ([], ["a", "b"])
    assert parse_judge('{"same": [["a"]], "apart": []}', ["a", "b"]) == ([], ["a", "b"])
    assert parse_judge('{"same": [{"members": ["a", "b"]}], "apart": []}', ["a", "b", "c"])[1] == ["c"]


def test_apply_writes_one_skill_moves_the_originals_and_forgets_them(cfg, tmp_path):
    cfg, tiers = workspace(tmp_path, cfg)
    pair = ["learned-claude-session-drive", "learned-claude-session-proof"]
    c = Consolidator(cfg, tiers=tiers, llm=ScriptedLLM([judge_reply(pair), merged_reply()]))
    out = c.sweep(apply=True)
    assert c.calls == 2, out                                  # one judgement for the group, one merge
    entry = out["groups"][0]
    assert entry["merged"][0]["ok"], entry["merged"][0]
    name = entry["merged"][0]["name"]
    assert name == "learned-claude-desktop-session"
    root = cfg.skills_dirs[0]
    merged = root / "learned" / name / "SKILL.md"
    s = parse_skill(merged)
    assert s and s.draft and s.name == name and "desktop app" in s.description
    assert "merged_from" in merged.read_text(encoding="utf-8")
    assert "desktop.screenshot" in s.body and "ImageGrab.grab()" in s.body
    # the originals are out of the roster, and inside skills/learned/_merged/<date>/
    names = {x.name for x in c.roster().values()}
    assert "learned-claude-session-drive" not in names and name in names
    archive = root / "learned" / "_merged"
    moved = list(archive.rglob("SKILL.md"))
    assert len(moved) == 2 and all("_merged" in m.parts for m in moved)
    day = next(d for d in archive.iterdir() if d.is_dir())
    manifest = json.loads((day / "manifest.json").read_text(encoding="utf-8"))
    assert manifest[0]["merged"] == name and len(manifest[0]["moved"]) == 2 and manifest[0]["restored"] is False
    # what the originals earned in tiers.db carries over, so the merge does not demote the job
    assert tiers.homes()[name] == ["daily_assistant"]
    assert tiers.last_used("skill")[name] >= tiers.last_used("skill")["learned-claude-session-drive"]
    assert sum(1 for n in tiers.last_used("skill") if n in pair) == 2   # the originals keep their own history


def test_the_loader_does_not_see_the_archive(cfg, tmp_path):
    cfg, tiers = workspace(tmp_path, cfg)
    c = Consolidator(cfg, tiers=tiers, llm=ScriptedLLM([judge_reply(["learned-claude-session-drive",
                                                                    "learned-claude-session-proof"]),
                                                       merged_reply()]))
    c.sweep(apply=True)
    assert not [s for s in load_roster(cfg.skills_dirs).values() if "session-drive" in s.name]


def test_unmerge_puts_the_originals_back(cfg, tmp_path):
    cfg, tiers = workspace(tmp_path, cfg)
    c = Consolidator(cfg, tiers=tiers, llm=ScriptedLLM([judge_reply(["learned-claude-session-drive",
                                                                    "learned-claude-session-proof"]),
                                                       merged_reply()]))
    name = c.sweep(apply=True)["groups"][0]["merged"][0]["name"]
    root = cfg.skills_dirs[0]
    assert c.unmerge(name)["ok"]
    names = {s.name for s in c.roster().values()}
    assert {"learned-claude-session-drive", "learned-claude-session-proof"} <= names and name not in names
    assert (root / "learned" / "learned-claude-session-drive" / "SKILL.md").read_text(encoding="utf-8") == DUP_A
    assert any(p.name == name for p in (root / "learned" / "_merged").rglob(name))   # archived, not deleted
    assert c.unmerge(name)["ok"] is False                       # and it is only undone once


def test_a_merge_that_dropped_a_command_is_retried_and_then_skipped(cfg, tmp_path):
    cfg, tiers = workspace(tmp_path, cfg)
    root = cfg.skills_dirs[0]
    drive = parse_skill(root / "learned" / "learned-claude-session-drive" / "SKILL.md")
    sloppy = merged_reply().replace('''   ```python
   shot = desktop.screenshot("claude-app.png", window="claude")
   ```''', "2. Take a screenshot of it.")
    assert missing_items(["learned-claude-session-drive"], {"learned-claude-session-drive": drive}, sloppy, [])
    c = Consolidator(cfg, tiers=tiers, llm=ScriptedLLM([judge_reply(["learned-claude-session-drive",
                                                                    "learned-claude-session-proof"]),
                                                       sloppy, sloppy]))
    out = c.sweep(apply=True)
    assert c.calls == 3                                          # judged, merged, retried once, then given up
    entry = out["groups"][0]
    assert entry["merged"] == [] and len(entry["skipped"]) == 1
    names = {x.name for x in c.roster().values()}
    assert "learned-claude-session-drive" in names and "learned-claude-session-proof" in names   # nothing moved
    assert not any((root / "learned" / n).exists() for n in ("learned-claude-desktop-session",
                                                           "learned-claude-desktop-session-2"))


def test_the_coverage_check_reads_whole_blocks_inline_code_and_paths():
    items = critical(DUP_A)
    assert {"block", "inline", "path"} <= {k for k, _ in items}
    skills = {"learned-claude-session-drive": Skill("learned-claude-session-drive", "d", DUP_A, "x")}
    assert not missing_items(["learned-claude-session-drive"], skills, DUP_A, [])
    lost = DUP_A.replace("ImageGrab.grab()", "grabbing the screen")
    assert [m["item"] for m in missing_items(["learned-claude-session-drive"], skills, lost, [])]
    assert missing_items(["learned-claude-session-drive"], skills, lost,
                         [{"item": "ImageGrab.grab()", "reason": "superseded by desktop.screenshot"}]) == []


def test_drops_written_on_the_same_line_are_read_and_kept_out_of_the_skill():
    reply = "---\nname: learned-x\ndescription: Use when x\n---\n# X\nrun `go.ps1`\n\nDROPS: [{\"from\": \"a\", \"item\": \"old.ps1\", \"reason\": \"gone\"}]"
    text, drops = parse_merged(reply)
    assert "DROPS" not in text and drops and drops[0]["item"] == "old.ps1"
