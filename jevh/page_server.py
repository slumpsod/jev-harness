"""Serve a handed-over HTML page over http on localhost, so the final gate opens it the way it is meant to be opened.

Opened straight from disk (file://), a page that is meant to be served looks broken when it isn't: module scripts are
blocked ("Access to script at 'file:///...' from origin 'null'"), fetch() of its own files fails, and a root-absolute
path ("/motion/core/motion.js") points at the drive's root. Live (Jev Design films, 2026-12-06): every film a worker
made was reported as "throws errors ... renders as a blank page", the answer was sent back, and one turn spent 40
minutes trying to make the film open from disk before the hour ran out.

What a URL path means is found on disk, in this order:
  1. a folder it was already found in (a site's assets all come from the same place)
  2. the page's folder, then each folder above it (a site whose root is above the page), up to `top`
  3. a folder one level inside one of those (a library served at "/", like jev-design's library/)
  4. the page's folder with the path's first part dropped (the page's folder mounted under a prefix, like /film/)
A page the harness copied into its artifact store is looked at from where it was made (the store keeps a note,
.origins/<name>, as the dashboard's preview does): copied away, a film's library and a page's app.js are not beside
it. Live (the bench's first runs): final() keeps a page in place only when it names neighbours in src/href, so a film
that loads "/motion/..." through import, and a page saved with save_artifact, were judged as lone copies.
A path found in 3 or 4 is reported in the check's note, so a reader can see what was assumed. A path found nowhere
is a 404 and is reported as a missing file. Only files inside those folders are served, and only on 127.0.0.1.
"""
from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

SKIP_DIRS = {"node_modules", "__pycache__", ".git", ".venv", "venv"}
MIME = {".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json", ".svg": "image/svg+xml",
        ".wasm": "application/wasm", ".css": "text/css", ".html": "text/html", ".htm": "text/html"}
ABOVE_WITHOUT_TOP = 2   # folders above the page that are looked in when there is no project to stop at


def origin_of(stored: Path) -> Path | None:
    """Where a page in the artifact store was made (repl/server.py _note_origin), if that file is still there."""
    try:
        path = Path((stored.parent / ".origins" / stored.name).read_text(encoding="utf-8").strip())
    except OSError:
        return None
    return path if path.is_file() else None


def bases_for(page: Path, top: Path | None) -> list[Path]:
    """The page's folder and the folders above it, nearest first: up to `top` (the project) when the page is in it,
    else ABOVE_WITHOUT_TOP of them. Never the home folder or a drive's root: nothing there is a site's root."""
    here = page.resolve().parent
    out = [here]
    try:
        top = top.resolve() if top else None
        within = top is not None and (here == top or top in here.parents)
    except OSError:
        within = False
    home = Path.home().resolve()
    for p in here.parents:
        if within and p != top and top not in p.parents:
            break
        if not within and len(out) > ABOVE_WITHOUT_TOP:
            break
        if p == home or p.parent == p:
            break
        out.append(p)
    return out


class Resolver:
    def __init__(self, page: Path, top: Path | None = None):
        self.page = page.resolve()                       # the file served as the page (the one handed over)
        self.origin = origin_of(self.page)               # where it was made, if it is a copy
        self.anchor = (self.origin or self.page).resolve()   # what its paths are relative to
        self.bases = bases_for(self.anchor, top)
        self.mounts: list[Path] = []          # folders paths were found in by rule 3, tried first next time
        self.assumed: dict[str, str] = {}     # "/motion/" -> "library" (shown in the note)
        self.missing: list[str] = []
        self._subs: dict[Path, list[Path]] = {}
        self.lock = threading.Lock()

    def _subdirs(self, b: Path) -> list[Path]:
        if b not in self._subs:
            try:
                self._subs[b] = sorted(d for d in b.iterdir() if d.is_dir() and not d.name.startswith(".")
                                       and d.name not in SKIP_DIRS)
            except OSError:
                self._subs[b] = []
        return self._subs[b]

    @staticmethod
    def _file(base: Path, rel: str) -> Path | None:
        try:
            f = (base / rel).resolve()
            return f if f.is_file() and (f == base or base.resolve() in f.parents) else None
        except (OSError, ValueError):
            return None

    def resolve(self, url_path: str) -> Path | None:
        rel = unquote(urlsplit(url_path).path).lstrip("/")
        if not rel or rel.endswith("/"):
            rel += "index.html"
        if ".." in Path(rel).parts:
            return None
        if rel == self.anchor.name:
            return self.page
        with self.lock:
            for b in self.mounts:
                if f := self._file(b, rel):
                    return f
            for b in self.bases:
                if f := self._file(b, rel):
                    return f
            for b in self.bases:
                for sub in self._subdirs(b):
                    if f := self._file(sub, rel):
                        self.mounts.append(sub)
                        self._note(rel.split("/")[0], sub)
                        return f
            head, _, rest = rel.partition("/")
            if rest and (f := self._file(self.bases[0], rest)):
                self.assumed.setdefault(f"/{head}/", "the page's folder")
                return f
            if not rel.endswith("favicon.ico"):
                self.missing.append("/" + rel)
            return None

    def _note(self, first: str, sub: Path) -> None:
        try:
            where = str(sub.relative_to(self.bases[-1]))
        except ValueError:
            where = sub.name
        self.assumed.setdefault(f"/{first}" + ("/" if "." not in first else ""), where)


class _Handler(SimpleHTTPRequestHandler):
    resolver: Resolver

    def __init__(self, *a, resolver: Resolver, **k):
        self.resolver = resolver
        super().__init__(*a, **k)

    def translate_path(self, path: str) -> str:
        f = self.resolver.resolve(path)
        return str(f) if f else str(self.resolver.bases[0] / "__jevh_no_such_file__" / "x")   # a 404

    def guess_type(self, path) -> str:
        return MIME.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

    def list_directory(self, path):   # never list a folder
        self.send_error(404)
        return None

    def log_message(self, *a) -> None:
        pass


class PageServer:
    """with PageServer(page, top) as s: tab.goto(s.url) ... s.resolver.missing / .assumed"""

    def __init__(self, page: Path, top: Path | None = None):
        self.resolver = Resolver(page, top)
        self.httpd: ThreadingHTTPServer | None = None

    def __enter__(self) -> "PageServer":
        class Server(ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 128
        self.httpd = Server(("127.0.0.1", 0), partial(_Handler, resolver=self.resolver))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

    @property
    def url(self) -> str:
        assert self.httpd
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/{self.resolver.anchor.name}"
