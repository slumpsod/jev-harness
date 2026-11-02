"""What the Artifacts panel can show of a file, the same on a phone as on a computer (evals/bench/artifact_preview.py).

A preview link (/view/<capability>/<session>/<path>) carries a capability for that one session's files instead of the
dashboard's API token: a generated page can read its own address, and a media player or a sandboxed frame may send no cookie
(iOS), so the link has to work by itself and must be worth little if it leaks. It serves files read-only, never the harness's
own (the conversation, the REPL's state), and stops working when the dashboard restarts.

Paged documents become pictures here rather than in the browser: an iPhone shows only the first page of a PDF in a frame, and
no browser shows Word, Excel, PowerPoint or TIFF at all. PyMuPDF reads them; without it they fall back to a download.
"""
from __future__ import annotations

import hashlib
import hmac
import mimetypes
import tarfile
import threading
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif", ".ico", ".heic", ".heif"}
VIDEO = {".mp4", ".m4v", ".mov", ".webm", ".ogv", ".mkv", ".avi"}
AUDIO = {".mp3", ".wav", ".ogg", ".oga", ".opus", ".flac", ".m4a", ".aac"}
DOCUMENT = {".pdf", ".docx", ".xlsx", ".pptx", ".epub", ".xps", ".tif", ".tiff"}
ARCHIVE = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz"}
TABLE = {".csv", ".tsv"}
MARKDOWN = {".md", ".markdown"}
HTML = {".html", ".htm"}
HARNESS_FILES = {"checkpoint.json", "checkpoint.tmp", "repl_state.pkl", "repl_state.pkl.tmp"}
SNIFF_BYTES = 4096
MAX_PAGES = 300        # pages of one document offered (each is rendered only when it is scrolled to)
MAX_LISTED = 2000      # entries of one archive listed
PAGE_WIDTHS = (480, 2000)   # the width a page may be asked for, in pixels

for _ext, _type in ((".mov", "video/quicktime"), (".m4v", "video/mp4"), (".mkv", "video/x-matroska"), (".ogv", "video/ogg"),
                    (".heic", "image/heic"), (".heif", "image/heif"), (".avif", "image/avif"), (".webp", "image/webp"),
                    (".md", "text/markdown"), (".csv", "text/csv"), (".tsv", "text/tab-separated-values"),
                    (".log", "text/plain"), (".bat", "text/plain"), (".cmd", "text/plain"), (".ps1", "text/plain"),
                    (".sh", "text/plain"), (".ts", "text/plain"), (".yaml", "text/plain"), (".yml", "text/plain"),
                    (".toml", "text/plain"), (".ini", "text/plain"), (".env", "text/plain")):
    mimetypes.add_type(_type, _ext)

_mupdf_lock = threading.Lock()   # (MuPDF is not safe across threads, and a dashboard serves several at once)


def capability(secret: str, session: str) -> str:
    return hmac.new(secret.encode(), f"view:{session}".encode(), hashlib.sha256).hexdigest()[:32]


def capability_ok(secret: str, session: str, cap: str) -> bool:
    return hmac.compare_digest(capability(secret, session), str(cap))


def view_path_ok(secret: str, path: str) -> bool:
    """Does this request's path carry a valid capability? (/view/<cap>/<session>/...)"""
    parts = path.split("/", 4)
    return len(parts) == 5 and parts[1] == "view" and capability_ok(secret, parts[3], parts[2])


def looks_like_text(p: Path) -> bool:
    try:
        head = p.read_bytes()[:SNIFF_BYTES] if p.stat().st_size <= SNIFF_BYTES else _head(p)
    except OSError:
        return False
    if b"\0" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:
        return e.start >= len(head) - 4   # (cut in the middle of a character at the end)
    return True


def _head(p: Path) -> bytes:
    with open(p, "rb") as f:
        return f.read(SNIFF_BYTES)


def kind_of(p: Path) -> str:
    ext = p.suffix.lower()
    for kind, group in (("image", IMAGE), ("video", VIDEO), ("audio", AUDIO), ("document", DOCUMENT), ("html", HTML),
                        ("markdown", MARKDOWN), ("table", TABLE)):
        if ext in group:
            return kind
    if ext in ARCHIVE and (zipfile.is_zipfile(p) or tarfile.is_tarfile(p)):
        return "archive"
    return "text" if looks_like_text(p) else "other"


def media_type(p: Path) -> str:
    """What to send it as: its type, text when it reads as text, else bytes to save (never bytes shown as text)."""
    known = mimetypes.guess_type(p.name)[0]
    if known:
        return known
    return "text/plain; charset=utf-8" if looks_like_text(p) else "application/octet-stream"


def private(p: Path, root: Path) -> bool:
    """The harness's own files, and its log of each step: what a session's files are not."""
    rel = p.relative_to(root)
    return p.name in HARNESS_FILES or p.name.endswith(".tmp") or "thinking" in rel.parts[1:2] or ".origins" in rel.parts


def url(secret: str, sessions: Path, p: Path) -> str | None:
    """A file's preview link, or None when it is not in a session's folder."""
    try:
        rel = p.resolve().relative_to(Path(sessions).resolve())
    except ValueError:
        return None
    session = rel.parts[0]
    return f"/view/{capability(secret, session)}/{quote(session)}/" + "/".join(quote(x) for x in rel.parts[1:])


def origin_of(stored: Path) -> Path | None:
    """Where a stored page was made (repl/server.py keeps it): opened there, its neighbours load."""
    note = stored.parent / ".origins" / stored.name
    try:
        path = Path(note.read_text(encoding="utf-8").strip())
    except OSError:
        return None
    return path if path.is_file() else None


def describe(secret: str, sessions: Path, p: Path) -> dict[str, Any]:
    """What the panel needs to show one stored file."""
    kind, view = kind_of(p), url(secret, sessions, p)
    opened = view
    if kind == "html" and (origin := origin_of(p)) is not None:
        opened = url(secret, sessions, origin) or view
    return {"kind": kind, "view": opened, "download": f"{view}?as=download" if view else None}


def pages(p: Path) -> int:
    import fitz   # (PyMuPDF: dashboard extra)
    with _mupdf_lock, fitz.open(p) as doc:
        return doc.page_count


def page_png(p: Path, n: int, width: int) -> bytes:
    import fitz
    width = max(PAGE_WIDTHS[0], min(PAGE_WIDTHS[1], int(width)))
    with _mupdf_lock, fitz.open(p) as doc:
        page = doc[max(0, min(int(n), doc.page_count - 1))]
        scale = width / max(page.rect.width, 1)
        return page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")


def listing(p: Path) -> dict[str, Any]:
    """What is inside an archive, without unpacking it."""
    if zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as z:
            rows = [{"name": i.filename, "bytes": i.file_size} for i in z.infolist() if not i.is_dir()]
    else:
        with tarfile.open(p) as t:
            rows = [{"name": m.name, "bytes": m.size} for m in t.getmembers() if m.isfile()]
    return {"total": len(rows), "entries": rows[:MAX_LISTED]}
