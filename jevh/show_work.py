"""What a running task has made so far, for an answer to "how's it going?" that shows the work and not only describes it.

The harness finds it without a model call, so it works while the worker's code runs for ten minutes and costs the model
server nothing (one slot, as on Strata, loses its prompt cache to any side call: docs/architecture/16-interjection.md):

  - files in the worker's folder and the artifact store that changed since its task began,
  - files outside those that its code named by path ("C:/renders/frame.png") and that changed since then,
  - a picture of the browser page it has open, when the dashboard can see that browser (Harness.live_picture).

What is found is copied into <session>/updates/, because it is a snapshot: a copy under the artifact store's own names would
be handed over by a later final(artifacts=["page.html"]) in place of the finished file (repl/server.py _resolve_artifact),
and a link there makes the worker's own later save_artifact() fail (shutil.SameFileError). The Artifacts panel lists
updates/ beside the store, marked as drafts.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
from pathlib import Path
from typing import Iterable

PICTURE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}   # (what a browser draws in the chat: dashboard SHOWN_IMG)
SHOWN = {".svg", ".mp4", ".m4v", ".mov", ".webm", ".mp3", ".wav", ".ogg", ".flac", ".m4a", ".pdf", ".html", ".htm",
         ".docx", ".xlsx", ".pptx", ".epub"}
WRITTEN = {".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".log", ".xml", ".srt"}
CODE = {".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".css", ".sh", ".ps1", ".c", ".cpp", ".h", ".rs", ".go", ".java", ".sql",
        ".ipynb"}
TIERS = (PICTURE, SHOWN, WRITTEN, CODE)
KNOWN = PICTURE | SHOWN | WRITTEN | CODE

SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "venv", "site-packages", "thinking", "from-devices", "browsers",
             "uploads", ".origins", "updates", ".pytest_cache", ".ruff_cache", "dist-info"}
HARNESS_FILES = {"checkpoint.json", "checkpoint.tmp", "repl_state.pkl", "repl_state.pkl.tmp", "GOAL.md", "baseline_hashes.json"}
# What a worker often writes for itself: a real ComfyUI session's folder held d1-d7.txt, diag1-9.txt and gen11-16.txt. One or
# two such files in its folder may be the work (part1.txt); more than LOOSE_MAX are its notes, and are left out.
LOOSE = {".txt", ".json", ".jsonl", ".log", ".yaml", ".yml", ".xml"}
LOOSE_MAX = 3
SECRET = re.compile(r"secret|token|credential|password|passwd|api[_-]?key|private[_-]?key|cookies?\b|^\.env", re.I)
MAX_SCANNED = 3000        # files looked at per folder: a task that unpacked a repository is not walked to its end
MAX_DEPTH = 4
MAX_COPY = 100 * 1024 * 1024   # bigger than this is not copied for an update (a long video): the finished one comes at the end
QUOTED = re.compile(r"""["']([^"'\n]{1,260}\.[A-Za-z0-9]{1,8})["']""")
ABSOLUTE = re.compile(r"""(?:[A-Za-z]:[\\/]|/)[^\s"'`<>|*?()]{1,260}\.[A-Za-z0-9]{1,8}""")
ABSOLUTE_FOLDER = re.compile(r"""["']((?:[A-Za-z]:[\\/]|/)[^"'\n]{1,260}?)[\\/]?["']""")
BARE_NAME = re.compile(r"""[\w\-]+(?:\.[\w\-]+)*\.(?:""" + "|".join(sorted(e[1:] for e in KNOWN)) + r""")\b""", re.I)
NEARBY = re.compile(r"""(?:src|href)\s*=\s*["'](?![a-z]+:|//|/|#|["'])""", re.I)


def wanted(p: Path) -> bool:
    """A kind of file someone would look at, and not one of the harness's own or one that may hold a secret."""
    return p.suffix.lower() in KNOWN and p.name not in HARNESS_FILES and not p.name.startswith(".") and not SECRET.search(p.name)


def _walk(root: Path) -> Iterable[Path]:
    seen, base = 0, len(root.parts)
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")
                   and len(Path(folder).parts) - base < MAX_DEPTH]
        for name in names:
            seen += 1
            if seen > MAX_SCANNED:
                return
            yield Path(folder) / name


def named_in(texts: Iterable[str], workdir: Path) -> list[Path]:
    """Files a worker's code or output named. A task told to write to a folder of the user's never touches its own. Code often
    builds the path (live: OUT = "C:/.../files", then os.path.join(OUT, "chart1.png")), so a folder it named counts for the file
    names it also named: never the folder's other files, which may be anything of the user's."""
    found: dict[str, Path] = {}
    folders: dict[str, Path] = {}
    names: set[str] = set()

    def note(p: Path) -> None:
        with contextlib.suppress(OSError, ValueError):
            if p.suffix.lower() in KNOWN and p.is_file():
                found.setdefault(str(p.resolve()), p.resolve())

    for text in texts:
        text = str(text).replace("\\\\", "\\")
        names |= set(BARE_NAME.findall(text))
        for m in [*QUOTED.findall(text), *ABSOLUTE.findall(text)]:
            note(Path(m) if Path(m).is_absolute() else workdir / m)
        for m in ABSOLUTE_FOLDER.findall(text):
            with contextlib.suppress(OSError, ValueError):
                if Path(m).is_dir():
                    folders.setdefault(str(Path(m).resolve()), Path(m).resolve())
    for folder in folders.values():
        for name in names:
            note(folder / name)
    return list(found.values())


def gather(roots: Iterable[Path], named: Iterable[Path], since: float, shown: dict[str, tuple[float, int]],
           limit: int = 4, store: Path | None = None) -> list[Path]:
    """The work worth showing: what changed since the task began and has not been shown as it is now. Pictures first, then
    what opens by itself, then writing, then code, newest first; no more than two of a kind while other kinds wait, so twenty
    frames of an animation do not hide the report. `store`: the artifact store, whose files were saved on purpose."""
    files: dict[str, tuple[Path, float, int]] = {}
    folders = [Path(r).resolve() for r in roots if store is None or Path(r).resolve() != Path(store).resolve()]
    twins: set[tuple[str, int]] = set()   # (a file that is both in the worker's folder and in the artifact store: one is enough)
    for p in [*(f for r in roots if Path(r).is_dir() for f in _walk(Path(r))), *named]:
        try:
            if not wanted(p) or any(part in SKIP_DIRS for part in p.parts[-(MAX_DEPTH + 1):-1]):
                continue
            st = p.stat()
        except OSError:
            continue
        key = str(p.resolve())
        if st.st_mtime < since or st.st_size == 0 or (shown.get(key) == (st.st_mtime, st.st_size)) or key in files:
            continue
        if (p.name, st.st_size) in twins or f"{p.name}|{st.st_size}" in shown:
            continue
        twins.add((p.name, st.st_size))
        files[key] = (p, st.st_mtime, st.st_size)
    loose = [k for k, (p, _, _) in files.items() if p.suffix.lower() in LOOSE and any(p.resolve().is_relative_to(f) for f in folders)]
    if len(loose) > LOOSE_MAX:
        for k in loose:
            del files[k]
    tiers: list[list[Path]] = [[] for _ in TIERS]
    for p, _, _ in sorted(files.values(), key=lambda f: f[1], reverse=True):
        next(tiers[i] for i, t in enumerate(TIERS) if p.suffix.lower() in t).append(p)
    out = [p for tier in tiers for p in tier[:2]][:limit]
    for tier in tiers:   # room left: the rest, in the same order
        out += [p for p in tier[2:] if len(out) < limit]
        out = out[:limit]
    return out


def links_nearby(p: Path) -> bool:
    """A web page that loads files beside it: a copy away from them would open broken (repl/server.py _links_nearby)."""
    if p.suffix.lower() not in (".html", ".htm"):
        return False
    try:
        return bool(NEARBY.search(p.read_bytes()[:2_000_000].decode("utf-8", errors="replace")))
    except OSError:
        return False


def take(files: Iterable[Path], folder: Path, session_dir: Path, artifacts: Path) -> list[Path]:
    """Copies of `files` as they are now, in `folder`. A file already in the artifact store is sent as it is, and so is a page
    with neighbours inside the session's own folders; one that cannot be read right now (being written, on Windows) is left out."""
    out: list[Path] = []
    for p in files:
        try:
            r = p.resolve()
            if r.is_relative_to(artifacts.resolve()):
                out.append(r)
            elif links_nearby(r) and r.is_relative_to(session_dir.resolve()):
                out.append(r)
            elif r.stat().st_size <= MAX_COPY:
                folder.mkdir(parents=True, exist_ok=True)
                dest, n = folder / r.name, 2
                while dest.exists():
                    dest, n = folder / f"{r.stem}-{n}{r.suffix}", n + 1
                shutil.copyfile(r, dest)   # (a new time stamp: the panel lists it as of now)
                out.append(dest)
        except OSError:
            continue
    return out
