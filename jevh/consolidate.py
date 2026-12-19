"""Consolidation: learned skills pile up one per run, and many are the same job written twice.

After a multi-step task the learner writes a skills/learned/learned-<slug>/SKILL.md (jevh/learn.py). One run per
run means near-duplicates: on this machine 76 learned skills, 74 still drafts, about 9 of them variations of
"drive / verify a Claude Code session through the desktop app" and 24 learned-atlas-* phases of one research
project. Every one of them is a roster entry Jev has to look through (docs/architecture/24-tiers.md), so the
picker gets blander the more the list repeats itself.

This finds the skills that are really the same job and merges each group into one SKILL.md, deleting nothing:

1. Candidates first, with no model call: skills are compared on what they say they are for - the name, the
   description, the headings and the "<!-- learned <date> from: <task> -->" line - by idf-weighted word overlap
   (jevh/tiers.py counts words that way already). Only plausible groups reach the model.
2. One judgement call per group, with the harness's own model (config models.strong, else the default persona's
   model, the way jevh/review.py picks its reviewer, at temperature 0): which members are the same job, which
   only look alike. A false merge is the costly error - one guide covering two different jobs misleads the worker
   - so when the model is unsure it must keep them apart, and one member may be kept on its own.
3. An accepted group is merged by the model into ONE SKILL.md (frontmatter: learned-<slug>, a description covering
   every original's "Use when", draft: true, merged_from: [names]). The merge is then checked mechanically:
   every code block, command and path of every original must appear in the merged body, or be listed by the model
   under DROPS: as a deliberate drop with a reason. A merge that fails the check is retried once, then skipped.
4. Safety: `paragon skills consolidate` is a dry run by default and writes nothing. --apply writes each merged skill
   and MOVES its originals to skills/learned/_merged/<date>/ - out of the roster, because the loader skips folders
   starting with "_" (jevh/skills.py) - and records the move in manifest.json there, so `paragon skills unmerge <name>`
   puts them back. The usage and homes the originals had in tiers.db carry over to the merged skill (uses summed,
   newest date, every home: jevh/tiers.py:carry_over), so a merge never demotes a skill the worker uses.

By default only skills/learned/** is considered; --all adds your own skills from the roots in config skills_dirs,
--shipped the ones the harness ships (in git, so everyone else gets them too: rarely what you want). The dashboard's
Memory tab has the same two steps: "Find similar skills" runs the dry run, each group it lists has a Merge button.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from .config import ROOT
from .learn import slug
from .skills import load_roster, parse_skill
from .tiers import words

DATE = "%Y-%m-%d"
MIN_COS = 0.22          # the candidate cut-off: tuned on this machine's 75 learned skills (consolidate_result.md)
MAX_GROUP = 12          # a bigger component is cut to its strongest edges: one call stays readable
MEMBER_CHARS = 1500     # of each member the judge reads: enough to tell jobs apart, without repeating whole bodies
MERGE_CHARS = 9000      # a whole guide for the merge: it has to copy their commands and paths, not paraphrase them
MERGED_DIR = "_merged"   # skills/learned/_merged/<date>/: out of the roster, never deleted
MANIFEST = "manifest.json"


# --------------------------------------------------- what a skill says it is for -------------------
HEAD = re.compile(r"^#{1,4}\s+(.+)$", re.M)
LEARNED = re.compile(r"<!--\s*learned\s+\S+\s+from:\s*(.+?)\s*-->|<!--\s*\d{4}-\d\d-\d\d:\s*(.+?)\s*-->")
FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
INLINE = re.compile(r"`([^`\n]{4,160})`")
# a path (something with a / or a \) or a file name with a known suffix: what a worker acts on, so what a merge
# may not lose
PATHISH = re.compile(r"[A-Za-z0-9_.\-~][A-Za-z0-9_.\-/\\]*[/\\][A-Za-z0-9_.\-/\\]*"
                     r"|[A-Za-z0-9_./\\-]+\.(?:py|md|json|ya?ml|txt|html|exe|ps1|sh|csv|db|jsonl|png|sql)\b")
SUFFIX = re.compile(r"\.(?:py|md|json|ya?ml|txt|html|exe|ps1|sh|csv|db|jsonl|png|sql|ipynb)\b")


def fingerprint(skill) -> str:
    """What the cheap match reads: name, description, headings and the task it was learned from - not the body.
    Two guides for one job say the same thing here; two guides for different jobs rarely do."""
    name = skill.name.replace("-", " ").replace("_", " ")
    heads = " ".join(HEAD.findall(skill.body))
    tasks = " ".join((a or b or "").strip() for a, b in LEARNED.findall(skill.body))
    return f"{name} {skill.description} {heads} {tasks}"


def tokens(text: str) -> set[str]:
    """The words of a fingerprint: jevh/tiers.py's own view of text (stopwords and short junk out, light stemming)."""
    return words(text)


def cosine(a: set[str], b: set[str], idf: dict[str, float]) -> float:
    """idf-weighted word overlap, normalised: identical word sets -> 1.0, nothing shared -> 0.0. A word most
    skills share ("claude", "session") counts little; one only a few have ("invoice", "hydras") counts a lot."""
    shared = a & b
    if not shared:
        return 0.0
    num = sum(idf[w] for w in shared)
    return num / math.sqrt(sum(idf[w] for w in a) * sum(idf[w] for w in b))


def candidates(roster: dict[str, Any], min_cos: float = MIN_COS, max_group: int = MAX_GROUP) -> list[list[str]]:
    """Groups of skills that say they are for the same work, with no model involved: idf weights over the whole
    list, then the connected components of the pairs whose overlap is strong enough. A component over `max_group`
    is cut back to its strongest edges - such a component is usually one project's many phases, exactly where the
    judgement matters most, and one model call has to stay readable."""
    names = sorted(roster)
    docs = {n: tokens(fingerprint(roster[n])) for n in names}
    df: Counter = Counter()
    for doc in docs.values():
        df.update(doc)
    n_docs = max(len(docs), 1)
    idf = {w: math.log(1 + n_docs / c) for w, c in df.items()}
    edges = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            c = cosine(docs[a], docs[b], idf)
            if c >= min_cos:
                edges.append((c, a, b))
    parent = {n: n for n in names}
    size = {n: 1 for n in names}

    def root(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for _, a, b in sorted(edges, key=lambda e: -e[0]):       # strongest edges first, never past max_group
        ra, rb = root(a), root(b)
        if ra != rb and size[ra] + size[rb] <= max_group:
            parent[rb] = ra
            size[ra] += size[rb]
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(root(n), []).append(n)
    return sorted((sorted(g) for g in groups.values() if len(g) > 1), key=lambda g: (-len(g), g[0]))


# ----------------------------------------------------------------- the model's two calls ------------------
JUDGE_PROMPT = """These skill guides were written by this harness on different runs. Decide which of them are
really ONE job: the same procedure a worker would follow next time. The rest only look alike - different jobs
that share words, or steps of one project that are genuinely different work.

{members}

Reply with JSON only, nothing else:
{{"same": [{{"members": ["<name>", "<name>"], "why": "<one line>"}}],
 "apart": [{{"name": "<name>", "why": "<one line>"}}]}}

These skills were grouped because their names, descriptions, headings and the tasks they were learned from overlap,
so most groups do contain at least one pair that is one job written twice. But "sounds similar" is not "one job":
compare what the worker would DO, not what the titles resemble.

Rules:
- Every name you are given appears exactly once: in one "same" group, or in "apart".
- A "same" group of one name is wrong: put that name in "apart" instead.
- A wrong merge is the expensive mistake: one guide covering two different jobs misleads the worker, who then
  follows steps that do not fit. When you are not sure, keep the skills apart.
- Phases of one project (a research run, a build) are usually different jobs: merge only what a worker would
  otherwise repeat in full."""

MERGE_PROMPT = """The skill guides below are one job, learned on different runs. Write ONE SKILL.md that replaces
them.

Keep every concrete step, code block, command, file path, setting and gotcha from every guide, deduplicated. When
two guides disagree, keep both and say which to try first. Keep the bullets of their "Lessons from past runs"
sections. Never turn a command, a path or a number into a vague summary: the guide is worth exactly what is in it.

Write the file first:

```
---
name: learned-<slug>
description: Use when <one sentence covering what every guide below is for>
draft: true
merged_from: [<every guide you are replacing>]
---
# <title>
<the merged steps, commands, paths, pitfalls and lessons>
```

Then finish with a line containing exactly DROPS: followed by a JSON list of what you left out of the file above -
usually an empty list: [{{"from": "<one of the guide names>", "item": "<the code, command or path you left out>",
"reason": "<why it is safe to leave out>"}}]

Guides:
{members}"""

RETRY_NOTE = """

A previous attempt lost these from the merged file - they must appear in the body, or be listed under DROPS: with a
reason. Do not lose them again:
{missing}"""


def member_card(skill, budget: int = MEMBER_CHARS) -> str:
    """What the model sees of one skill: enough to tell two jobs apart, without reading every body twice."""
    heads = "; ".join(HEAD.findall(skill.body)[:12])
    tasks = "; ".join((a or b or "").strip()[:150] for a, b in LEARNED.findall(skill.body)[:4])
    body = re.sub(r"```.*?```", "(code)", skill.body, flags=re.S)
    return (f"### {skill.name}"
            + (" (draft: one run, not reviewed)" if skill.draft else "")
            + f"\nfor: {skill.description}\nheadings: {heads}\nlearned from: {tasks}\n"
            + f"body (code blocks cut out): {body[:budget].strip()}")


def member_full(skill, budget: int = MERGE_CHARS) -> str:
    """What the merge model sees of one skill: the whole guide. It has to copy their commands and paths into the new
    file, so nothing may be cut out of it the way the judge's card cuts bodies."""
    return (f"### {skill.name}" + (" (draft)" if skill.draft else "") + f"\n{skill.body[:budget].strip()}\n")


def judge_prompt(skills: dict[str, Any], names: list[str]) -> str:
    return JUDGE_PROMPT.format(members="\n\n".join(member_card(skills[n]) for n in names))


def parse_judge(text: str, names: list[str]) -> tuple[list[list[str]], list[str]]:
    """The model's JSON -> (groups of 2+ that are one job, names to keep apart). Anything unusable, unnamed twice
    or left out lands in "apart": a reply we cannot trust must not merge anything."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return [], sorted(names)
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return [], sorted(names)
    if not isinstance(data, dict):
        return [], sorted(names)
    given, seen, clusters = set(names), set(), []
    for g in data.get("same") or []:
        raw = g.get("members") if isinstance(g, dict) else g
        members = {str(x).strip() for x in (raw or [])} & (given - seen)
        if len(members) >= 2:
            clusters.append({"members": sorted(members), "why": str(g.get("why") or "").strip()})
            seen |= members
    named = {str(x.get("name") if isinstance(x, dict) else x).strip() for x in data.get("apart") or []}
    return clusters, sorted((named & (given - seen)) | (given - seen))


def parse_merged(text: str) -> tuple[str, list[dict]]:
    """The merge reply -> its SKILL.md (from the frontmatter on, fenced markdown stripped the way jevh/learn.py
    does) and the drops it named."""
    text = re.sub(r"^```(?:markdown|md)?\s*\n|\n```\s*$", "", text.strip())
    drops: list[dict] = []
    cut = re.search(r"^DROPS:", text, re.M)   # (alone on its line, or "DROPS: []" on one)
    if cut:
        m = re.search(r"\[.*\]", text[cut.end():], re.S)
        if m:
            try:
                drops = [d for d in json.loads(m.group(0)) if isinstance(d, dict)]
            except json.JSONDecodeError:
                drops = []
        text = text[:cut.start()]
    m = re.search(r"^---\s*\n(.*?)\n---", text, re.S | re.M)
    return (text[m.start():].strip() if m else ""), drops


def norm(text: str) -> str:
    """For comparing concrete items: the spacing and the case do not matter, what is written does."""
    return " ".join(text.split()).lower()


def critical(text: str) -> list[tuple[str, str]]:
    """What a guide may not lose, as (kind, item): every fenced code block, every inline code span, and every path
    or command written in prose. These are the parts a worker acts on; the prose around them is free to move."""
    items: list[tuple[str, str]] = []
    for block in FENCE.findall(text):
        if len(norm(block)) >= 4:
            items.append(("block", block.strip()))
    prose = FENCE.sub(" ", text)
    for span in INLINE.findall(prose):
        if len(norm(span)) >= 4:
            items.append(("inline", span.strip()))
    prose = INLINE.sub(" ", prose)
    for token in PATHISH.findall(prose):
        if len(norm(token)) >= 4 and is_path(token):
            items.append(("path", token.strip()))
    return items


def is_path(token: str) -> bool:
    """A slash-token only counts as a path when it really is one - an extension, a ~, a drive letter, a leading "./".
    Prose writes "loosen/delete" and "name/pattern"; a merge is not obliged to keep those, and a false loss would
    skip a group that is actually fine."""
    return bool(SUFFIX.search(token) or token.startswith(("~", "./", ".\\"))
                or re.match(r"^[A-Za-z]:[\\/]", token))


def survives(item: str, body: str) -> bool:
    """Is the item still in the merged body? A code block counts as kept when every line that carries something
    (4+ chars) is somewhere in the body: a merge may reorder and reword lines, it may not drop a command."""
    n = norm(item)
    if n in body:
        return True
    lines = [norm(line) for line in item.splitlines() if len(norm(line)) >= 4]
    return bool(lines) and all(line in body for line in lines)


def accepted_by_drop(item: str, drops: list[dict]) -> bool:
    """A drop counts as deliberate only when the model named it: the item, or something that clearly contains it,
    listed with a reason."""
    n = norm(item)
    for d in drops:
        named = norm(str(d.get("item") or ""))
        if len(named) >= 4 and (named in n or n in named) and str(d.get("reason") or "").strip():
            return True
    return False


def missing_items(members: list[str], skills: dict[str, Any], body: str, drops: list[dict]) -> list[dict]:
    """The check that a merge kept the work: everything concrete in an original is either in the merged body or
    dropped on purpose, with a reason. -> what is missing; empty means the merge is good enough to write."""
    out = []
    for name in members:
        for kind, item in critical(skills[name].body):
            if survives(item, norm(body)) or accepted_by_drop(item, drops):
                continue
            out.append({"skill": name, "kind": kind, "item": item[:400]})
    return out

# ------------------------------------------------------------------- the model ---------------------------------
def model_block(cfg, model: str | dict | None = None) -> dict[str, Any]:
    """The model that judges and merges: `model` ("provider:model" or a block), else config models.strong, else
    the default persona's model - the way jevh/review.py picks its reviewer - always at temperature 0: the same
    skills must land in the same groups run after run, and a merge is not something to gamble on."""
    from .personas import load_personas
    if isinstance(model, dict):
        block = dict(model)
    elif model:
        provider, _, name = str(model).partition(":")
        if not name:
            raise ValueError(f"model must be provider:model, got {model!r}")
        block = {"provider": provider, "model": name}
    elif cfg.models.get("strong"):
        block = dict(cfg.models["strong"])
    else:
        personas = load_personas(cfg.personas_dirs)
        p = personas.get(cfg.default_persona) or next(iter(personas.values()))
        block = {k: v for k, v in p.model.items() if k != "fallback"}
    block.pop("think", None)          # the call has to end: a finite budget, as in review.reviewer_block
    block["temperature"] = 0
    return block


def tracked() -> set[str]:
    """The skill files git ships: --all must never touch them, --shipped knows what it is warning about. A machine
    without git counts everything under the checkout's own skills/ folder as shipped."""
    if shutil.which("git"):
        try:
            out = subprocess.run(["git", "ls-files", "skills"], cwd=ROOT, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=60)
            if out.returncode == 0:
                return {str((ROOT / p).resolve()) for p in out.stdout.split() if p.endswith("SKILL.md")}
        except (OSError, subprocess.SubprocessError):
            pass                                # (no usable git: fall through to the folder itself)
    return {str(p.resolve()) for p in (ROOT / "skills").rglob("SKILL.md")}


# ------------------------------------------------------------------- the run -----------------------------------
class Consolidator:
    """One consolidation run over a skills folder: candidate groups without a model, one judgement per group,
    the merge, and - only with --apply - the write and the move. Nothing here deletes a file; a merged skill's
    originals move to skills/learned/_merged/<date>/ and the manifest there lets `unmerge` put them back."""

    def __init__(self, cfg, tiers=None, llm=None, skills_dirs: Iterable[Path] | None = None):
        self.cfg = cfg
        self.roots = [Path(p) for p in (list(skills_dirs) if skills_dirs else cfg.skills_dirs)]
        self.home = self.roots[0]                       # orchestrator.skills_home: where learned skills live
        self.learned = self.home / "learned"
        self.tiers = tiers                              # tiers.db: usage and homes carry over to the merged skill
        self.llm = llm
        self.calls = 0                                  # model calls this run, for the cost line of the report

    def roster(self) -> dict[str, Any]:
        return load_roster(self.roots, [Path(d) / "_lessons" for d in self.roots])

    def considered(self, all_skills: bool = False, shipped: bool = False) -> dict[str, Any]:
        """Which skills a run may group: skills/learned/** (draft or approved) by default; your own skills from the
        other roots in config skills_dirs with --all; the skills the harness ships only with --shipped."""
        roster, ours = self.roster(), self.learned.resolve()
        git_tracked = tracked() if not shipped else set()
        out: dict[str, Any] = {}
        for name, s in roster.items():
            path = Path(s.path).resolve()
            if ours in path.parents:
                out[name] = s                             # learned: the default
                continue
            if all_skills and str(path) not in git_tracked:
                out[name] = s                             # yours: only with --all
        return out

    def llm_call(self, prompt: str) -> str:
        if self.llm is None:
            from .llm import make_llm
            self.llm = make_llm(model_block(self.cfg), self.cfg.providers)
        self.calls += 1
        return self.llm.chat([{"role": "user", "content": prompt}]).text

    def judge(self, skills: dict[str, Any], group: list[str]) -> tuple[list[dict], list[str]]:
        """One call: which of these are one job. An unusable reply keeps every skill apart."""
        return parse_judge(self.llm_call(judge_prompt(skills, group)), group)

    def merge(self, skills: dict[str, Any], members: list[str], why: str = "") -> dict:
        """One call: write one SKILL.md for `members`, then check it kept the work. A body that lost a command or a
        path is retried once with what went missing named, and then given up on: a vague merge is worse than two
        overlapping skills."""
        prompt = MERGE_PROMPT.format(members="\n\n".join(member_full(skills[n]) for n in members))
        text, drops, missing = "", [], [{"skill": m, "kind": "body", "item": "the guide"} for m in members]
        for attempt in (1, 2):
            reply = self.llm_call(prompt if attempt == 1 else prompt + RETRY_NOTE.format(missing=missing_note(missing)))
            text, drops = parse_merged(reply)
            missing = missing_items(members, skills, text, drops)
            if text and not missing:
                break
        return {"ok": bool(text) and not missing, "members": members, "why": why, "text": text,
                "dropped": drops, "missing": missing}

    def apply(self, skills: dict[str, Any], merged: dict) -> dict:
        """Write the merged skill and move its originals out of the roster. A dry run never calls this."""
        if not merged["ok"]:
            return {"ok": False, "why": "the merge lost concrete steps: "
                    + ", ".join(f"{m['skill']} ({m['kind']})" for m in merged["missing"][:6])}
        name = self.unique(self.merge_name(merged["text"], merged["members"]))
        dest = self.learned / name / "SKILL.md"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(self.frontmatter(merged["text"], name, merged["members"]), encoding="utf-8")
        if parse_skill(dest) is None:                 # unusable frontmatter: leave nothing behind (jevh/learn.py)
            shutil.rmtree(dest.parent, ignore_errors=True)
            return {"ok": False, "why": "the merged SKILL.md could not be parsed"}
        archive = self.learned / MERGED_DIR / time.strftime(DATE)
        archive.mkdir(parents=True, exist_ok=True)
        moved = []
        for member in merged["members"]:
            src = Path(skills[member].path).parent
            target = archive / src.name
            shutil.move(str(src), str(target))
            moved.append({"name": member, "from": str(src), "to": str(target)})
        entry = {"merged": name, "members": merged["members"], "why": merged["why"], "moved": moved,
                 "ts": time.time(), "restored": False}
        manifest = archive / MANIFEST
        history = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else []
        history.append(entry)
        manifest.write_text(json.dumps(history, indent=2), encoding="utf-8")
        carried = self.tiers.carry_over("skill", merged["members"], name) if self.tiers else {}
        return {"ok": True, "name": name, "path": str(dest), "members": merged["members"], "moved": moved,
                "tiers": carried, "archive": str(archive)}

    def unique(self, name: str) -> str:
        """learned-<name> is taken (a merge run again): the learner's own -2, -3 rule (jevh/learn.py)."""
        base, n = name, 2
        while (self.learned / name).exists():
            name, n = f"{base}-{n}", n + 1
        return name

    def merge_name(self, text: str, members: list[str]) -> str:
        """The merged skill's name: the one the model wrote if it is a proper learned-<slug>, else one made from
        the group."""
        m = re.search(r"^name:\s*(.+)$", text, re.M)
        name = (m.group(1).strip() if m else "")
        return name if re.fullmatch(r"learned-[a-z0-9-]+", name) else "learned-" + slug(" ".join(members))

    def frontmatter(self, text: str, name: str, members: list[str]) -> str:
        """The frontmatter a merged skill must have, whatever the model remembered to write: its name, a description
        covering every original, draft: true (a merge the user has not reviewed yet) and merged_from."""
        import yaml
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
        meta, body = {}, text
        if m:
            loaded = yaml.safe_load(m.group(1)) or {}
            meta = dict(loaded) if isinstance(loaded, dict) else {}
            body = text[m.end():]
        if not str(meta.get("description") or "").strip():
            roster = self.roster()
            meta["description"] = " ".join(roster[n].description for n in members if n in roster)[:700]
        meta.update({"name": name, "draft": True, "merged_from": members})
        head = yaml.safe_dump(meta, sort_keys=False, width=1000, allow_unicode=True)
        return f"---\n{head}---\n{body.strip()}\n"

    def unmerge(self, name: str) -> dict:
        """Put a merged skill back: its originals return to skills/learned/, the merged skill goes into the archive
        folder it was moved to, and the manifest records it. Nothing is deleted in either direction."""
        root, out = self.learned / MERGED_DIR, {"ok": False, "name": name, "restored": []}
        if not root.is_dir():
            out["why"] = f"nothing has been merged here yet ({root})"
            return out
        for manifest in sorted(root.glob(f"*/{MANIFEST}")):
            history = json.loads(manifest.read_text(encoding="utf-8"))
            for entry in history:
                if entry.get("merged") != name or entry.get("restored"):
                    continue
                archive = manifest.parent
                restored, stuck = [], []
                for mv in entry["moved"]:
                    src, target = Path(mv["to"]), Path(mv["from"])
                    if src.exists() and not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(src), str(target))
                        restored.append(mv["name"])
                    else:
                        stuck.append(mv["name"])       # already back, or its archive is gone: nothing overwritten
                merged_dir = self.learned / name
                if merged_dir.exists():                # the merged skill itself: out of the roster, into the archive
                    shutil.move(str(merged_dir), str(archive / name))
                entry["restored"], entry["restored_at"] = True, time.time()
                manifest.write_text(json.dumps(history, indent=2), encoding="utf-8")
                return {"ok": not stuck, "name": name, "restored": restored, "not_restored": stuck,
                        "why": f"already there again: {', '.join(stuck)}" if stuck else ""}
        out["why"] = f"no merge of {name} in {root}; nothing to put back"
        return out


    # -- one pass over the folder ---------------------------------------------------------
    def sweep(self, all_skills: bool = False, shipped: bool = False, apply: bool = False, min_cos: float = MIN_COS,
              max_group: int = MAX_GROUP, limit: int = 0) -> dict:
        """The run: every candidate group -> one judgement -> (with `apply`) one merge and one move per accepted
        cluster. -> a plain dict a report and the dashboard can both read."""
        skills = self.considered(all_skills, shipped)
        groups = candidates(skills, min_cos, max_group)[:limit or None]
        out: dict[str, Any] = {"skills": len(skills), "min_cos": min_cos, "max_group": max_group,
                               "apply": apply, "groups": []}
        for group in groups:
            clusters, apart = self.judge(skills, group)
            entry: dict[str, Any] = {"group": group, "same": clusters, "apart": apart, "merged": [], "skipped": []}
            for cluster in clusters:
                if not apply:
                    continue
                merged = self.merge(skills, cluster["members"], cluster["why"])
                if not merged["ok"]:
                    entry["skipped"].append({"members": cluster["members"],
                                             "why": "the merge lost concrete steps", "missing": merged["missing"]})
                    continue
                entry["merged"].append(self.apply(skills, {**merged, "why": cluster["why"]}))
            out["groups"].append(entry)
        out["calls"] = self.calls
        return out


def missing_note(missing: list[dict]) -> str:
    return "\n".join(f"- {m['skill']} ({m['kind']}): {m['item'][:160]}" for m in missing[:20]) or "(nothing)"


def report_lines(out: dict) -> list[str]:
    """The dry run's printout: every group, what would merge and why, what is kept apart and why, then the cost."""
    lines = [f"{out['skills']} skills looked at, {len(out['groups'])} candidate groups "
             f"(word overlap >= {out['min_cos']}), {out['calls']} model calls"]
    for i, g in enumerate(out["groups"], 1):
        lines.append(f"\ngroup {i}: {len(g['group'])} look alike: {', '.join(g['group'])}")
        for c in g["same"]:
            lines.append(f"  merge {len(c['members'])} into one: {', '.join(c['members'])}")
            if c.get("why"):
                lines.append(f"    why: {c['why']}")
        if g["apart"]:
            lines.append(f"  kept apart: {', '.join(g['apart'])}")
        for m in g["merged"]:
            lines.append(f"  {'merged' if m['ok'] else 'NOT merged'}: {m.get('name') or m.get('members')} "
                         f"-> {m.get('path', '')}")
            if not m["ok"]:
                lines.append(f"    why: {m['why']}")
                for miss in m.get("missing", [])[:6]:
                    lines.append(f"      lost {miss['kind']} of {miss['skill']}: {miss['item'][:120]}")
        for s in g["skipped"]:
            lines.append(f"  skipped: {', '.join(s['members'])} - {s['why']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    """`paragon skills consolidate [--apply] [--all] [--shipped] [--min-cos 0.22] [--max-group 12] [--limit N]
    [--model provider:model] [--config path]` - a dry run unless --apply; `paragon skills unmerge <name>` puts a merge
    back. (jevh/cli.py:subcommand wires "skills" to this.)"""
    from .config import load_config
    from .tiers import Tiers
    ap = argparse.ArgumentParser(prog="paragon skills", description="Merge skills that are really one job.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    co = sub.add_parser("consolidate", help="find skills that are the same job and merge each group")
    co.add_argument("--apply", action="store_true", help="write each merged skill and move its originals to "
                    f"skills/learned/{MERGED_DIR}/<today>/ (a dry run prints and writes nothing)")
    co.add_argument("--all", action="store_true", help="your other skills too, not only skills/learned/")
    co.add_argument("--shipped", action="store_true", help="even the skills the harness ships, which are in git")
    co.add_argument("--min-cos", type=float, default=MIN_COS, help="the word-overlap cut-off for candidate groups")
    co.add_argument("--max-group", type=int, default=MAX_GROUP, help="biggest group one model call judges")
    co.add_argument("--limit", type=int, default=0, help="judge at most this many groups (cost)")
    co.add_argument("--model", help="provider:model (default: config models.strong, else the default persona's)")
    co.add_argument("--config", help="another config.yaml: its skills_dirs say which skills folder you mean")
    un = sub.add_parser("unmerge", help="put a merged skill's originals back")
    un.add_argument("name")
    un.add_argument("--config")
    a = ap.parse_args(argv)

    cfg = load_config(a.config)
    tiers = Tiers(cfg.workspace / "tiers.db", cfg.raw.get("tiers"))
    c = Consolidator(cfg, tiers=tiers)
    if a.cmd == "unmerge":
        r = c.unmerge(a.name)
        print((f"put back: {r['name']}" if r["ok"] else f"not put back: {r['name']}")
              + (": " + ", ".join(r["restored"]) if r.get("restored") else "")
              + (f" - {r['why']}" if r["why"] else ""))
        return 0 if r["ok"] else 1
    if a.model:
        from .llm import make_llm
        c.llm = make_llm(model_block(cfg, a.model), cfg.providers)
    out = c.sweep(all_skills=a.all, shipped=a.shipped, apply=a.apply, min_cos=a.min_cos,
                 max_group=a.max_group, limit=a.limit)
    if a.apply and a.shipped:
        print("[warn] --shipped: skills the harness ships are in git; a moved one shows as deleted files there "
              "until you commit it")
    print("\n".join(report_lines(out)))
    print(f"\n{'applied' if a.apply else 'dry run: nothing written'}; "
          f"an applied merge is undone by paragon skills unmerge <name>")
    return 0
