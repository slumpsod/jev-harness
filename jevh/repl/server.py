"""Worker REPL process. Run as `python -u -m jevh.repl.server`.

Protocol: JSON lines. The host writes ops to our stdin; we answer on a private dup of
the original stdout. fd 1 is then pointed at stderr, so prints from subprocesses the
worker's code starts cannot corrupt the protocol. The same goes for stdin: ops are read
from a private dup of it, and fd 0 is pointed at the null device, so a subprocess that
reads its stdin (a prompt, a test calling input()) gets an end of file. Inheriting the
protocol pipe, it waited there until the step timed out, or swallowed the host's next
message (a callback's answer) and left the REPL waiting for it.

host -> repl   {"op": "init", "tools": {"alias": "module"}}
               {"op": "set", "name": ..., "value": ...}
               {"op": "exec", "code": ...}
               {"op": "reply", "value": ..., "error": str|null}      (answer to a call)
repl -> host   {"type": "ready"}
               {"type": "call", "name": ..., "args": [...], "kwargs": {...}}
               {"type": "waiting", "secs": float}      (the code said it may take this long; no answer)
               {"type": "result", "output": str, "error": bool, "final": {...}|null}
"""
from __future__ import annotations

import ast
import builtins
import contextlib
import filecmp
import functools
import importlib
import io
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import types
from pathlib import Path

_PROTO_OUT = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
os.dup2(2, 1)
_PROTO_IN = io.TextIOWrapper(os.fdopen(os.dup(0), "rb"), encoding="utf-8")
_NULL_IN = os.open(os.devnull, os.O_RDONLY)
os.dup2(_NULL_IN, 0)   # (on Windows this also makes the null device the process's standard input handle)
os.close(_NULL_IN)
sys.stdin = io.StringIO("")
ARTIFACTS = Path(os.environ.get("JEVH_ARTIFACTS", "artifacts")).resolve()


def _send(msg: dict) -> None:
    line = json.dumps(msg, ensure_ascii=False, default=str) + "\n"
    try:
        _PROTO_OUT.write(line)
    except UnicodeEncodeError:
        # a lone surrogate (half an emoji from a cut-off JSON string, an undecodable file name) cannot be written as
        # UTF-8: the write raised, the REPL died, and every variable the worker had went with it. (The text is encoded
        # whole before anything is written, so nothing half-written precedes this.)
        _PROTO_OUT.write(line.encode("utf-8", "replace").decode("utf-8"))
    _PROTO_OUT.flush()


def _recv() -> dict:
    line = _PROTO_IN.readline()
    if not line:
        sys.exit(0)
    return json.loads(line)


def _call(name: str, *args, **kwargs):
    _send({"type": "call", "name": name, "args": list(args), "kwargs": kwargs})
    msg = _recv()
    if msg.get("error"):
        raise RuntimeError(msg["error"])
    return msg.get("value")


_WAITING = [False]


@contextlib.contextmanager
def _waiting(secs):
    """A wait the running code asked for, with its length: the host does not count it as time gone quiet (Repl.run's
    `quiet`). What was not used of it is handed back, so a hang later in the same block is still stopped soon."""
    main = threading.current_thread() is threading.main_thread()   # (another thread's wait holds nothing up)
    if _WAITING[0] or not main or not isinstance(secs, (int, float)) or not 0.5 <= secs < 1e7:
        yield
        return
    _WAITING[0], t0 = True, time.monotonic()
    _send({"type": "waiting", "secs": float(secs)})
    try:
        yield
    finally:
        _WAITING[0] = False
        _send({"type": "waiting", "secs": min(0.0, time.monotonic() - t0 - secs)})


def _watch_waits() -> None:
    """time.sleep(n) and a subprocess's own timeout= are waits with a length: say so to the host."""
    sleep, wait, communicate = time.sleep, subprocess.Popen.wait, subprocess.Popen.communicate

    @functools.wraps(sleep)
    def sleep_(secs):
        with _waiting(secs):
            sleep(secs)

    @functools.wraps(wait)
    def wait_(self, timeout=None):
        with _waiting(timeout):
            return wait(self, timeout)

    @functools.wraps(communicate)
    def communicate_(self, input=None, timeout=None):  # noqa: A002 - subprocess's own name
        with _waiting(timeout):
            return communicate(self, input, timeout)
    time.sleep, subprocess.Popen.wait, subprocess.Popen.communicate = sleep_, wait_, communicate_


def need_minutes(minutes: float) -> None:
    """Say, before slow work in the same code block, that it may take this many minutes (a long calculation, a big
    search): in a team, code that goes quiet for longer than it said it would is stopped."""
    _send({"type": "waiting", "secs": max(0.0, float(minutes)) * 60})


def _no_input(*_a, **_k):
    raise RuntimeError("input() is not available; ask the user by finishing with final().")


builtins.input = _no_input

# ---------------------------------------------------------------- worker-facing API


def peek(x, n: int = 2000) -> str:
    """Preview any value without flooding your context."""
    s = x if isinstance(x, str) else repr(x)
    return s if len(s) <= n else f"{s[:n]}... [{len(s) - n} more chars]"


def llm_query(prompt: str, data=None) -> str:
    """Ask your own model a focused sub-question (e.g. about a slice of a big variable)."""
    return _call("llm_query", prompt, None if data is None else peek(data, 60000))


# look_at(): a file's picture shown to the worker's own model (the host's "look" handler, jevh.llm.see_image - the same one
# browser.look() and desktop.look() use). Issue #2 (session of a user reading scanned PDFs and photos): the worker found no
# way to look at a file, decided it had no vision and spent many steps installing OCR (pytesseract, a Tesseract installer,
# winget, rapidocr) for poor results.
LOOK_IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")
LOOK_SIDE = 1600       # px on the long side: a page's small print stays legible, a 12 MP phone photo stops costing ~10k tokens
LOOK_MAX_PAGES = 12    # pages of a PDF looked at when no `pages` are given (each is a model call)
LOOK_QUESTION = ("Transcribe all the text it shows, in reading order (tables as rows, keep every number, date, name and "
                 "amount exactly), then say briefly what else is there (a photo, a logo, a stamp, a signature, handwriting).")
OCR_MODULES = {"pytesseract", "tesseract", "easyocr", "rapidocr", "rapidocr_onnxruntime", "paddleocr", "ocrmypdf",
               "keras_ocr", "doctr"}
NO_OCR_HINT = ("(No OCR software needed: look_at(path, question) shows an image or a scanned PDF's pages to your own "
               "model, which reads them. Don't install OCR (pytesseract, Tesseract, easyocr, winget) for that.)")
_looked = 0


def _look_pages(src: Path, pages) -> tuple[list[tuple[str, str]], str]:
    """The pictures to show for `src`: [(label, image path)], and a note on pages left out. A PDF's pages are rendered,
    a photo is turned upright and scaled down, an image format the model may not take becomes PNG."""
    global _looked
    _looked += 1
    out_dir = Path(".look").resolve()   # (the host opens it: from its own working folder)
    out_dir.mkdir(exist_ok=True)
    stem = f"{_looked:02d}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', src.stem)[:40]}"
    suffix = src.suffix.lower()
    if suffix == ".pdf":
        try:
            try:
                import pymupdf as fitz
            except ImportError:   # (PyMuPDF before 1.24.3 has only its old name)
                import fitz
        except ImportError:
            raise RuntimeError("look_at() renders a PDF with PyMuPDF, which this Python doesn't have. Ask the user "
                               "before installing it (pip install pymupdf).") from None
        doc = fitz.open(str(src))
        count = doc.page_count
        wanted = _page_list(pages, count)
        note = "" if pages is not None or count <= LOOK_MAX_PAGES else \
            f"(pages {LOOK_MAX_PAGES + 1}-{count} of {count} not looked at: pass pages=[...] for them)"
        shots = []
        for n in wanted:
            page = doc[n - 1]
            zoom = LOOK_SIDE / max(page.rect.width, page.rect.height, 1)
            path = out_dir / f"{stem}-p{n}.png"
            page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(str(path))
            shots.append((f"page {n} of {count}", str(path)))
        doc.close()
        return shots, note
    if suffix not in LOOK_IMAGES:
        raise ValueError(f"look_at() takes an image ({', '.join(LOOK_IMAGES)}) or a PDF, not {src.suffix or 'this file'}"
                         " - read text files as text")
    try:
        from PIL import Image, ImageOps, ImageSequence
    except ImportError:   # no Pillow: what the model takes as it is
        if suffix in (".png", ".jpg", ".jpeg"):
            return [("the image", str(src))], ""
        raise RuntimeError(f"look_at() needs Pillow to convert a {suffix} image (ask the user before installing it)") from None
    with Image.open(src) as im:
        frames = [f.copy() for f in ImageSequence.Iterator(im)] if suffix in (".tif", ".tiff") else [im.copy()]
    count = len(frames)
    wanted = _page_list(pages, count)
    shots = []
    for n in wanted:
        img = ImageOps.exif_transpose(frames[n - 1])   # (a phone photo is stored on its side, with a tag saying so)
        if max(img.size) > LOOK_SIDE:
            img.thumbnail((LOOK_SIDE, LOOK_SIDE))
        photo = suffix in (".jpg", ".jpeg")
        path = out_dir / f"{stem}{f'-p{n}' if count > 1 else ''}.{'jpg' if photo else 'png'}"
        img = img.convert("RGB") if photo or img.mode not in ("RGB", "RGBA", "L", "LA") else img
        img.save(path, quality=90) if photo else img.save(path)
        shots.append((f"page {n} of {count}" if count > 1 else "the image", str(path)))
    return shots, ""


def _page_list(pages, count: int) -> list[int]:
    if pages is None:
        return list(range(1, min(count, LOOK_MAX_PAGES) + 1))
    wanted = [pages] if isinstance(pages, int) else list(pages)
    bad = [p for p in wanted if not isinstance(p, int) or not 1 <= p <= count]
    if bad:
        raise ValueError(f"pages are numbered 1-{count}; got {bad}")
    return wanted


TEXT_LAYER = "(read from the PDF's text layer: no picture was needed; look_at(..., see=True) to look at the page)"
TEXT_MIN = 80    # characters of a page's text layer for it to be read as text (a scan has none, or a few stray ones)


def _text_pages(src: Path, pages) -> tuple[dict[int, str], list[int], int]:
    """A PDF's pages that have a text layer: ({page: text}, the pages without one, page count)."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return {}, [], 0
    with fitz.open(str(src)) as doc:
        count = doc.page_count
        wanted = _page_list(pages, count)
        texts = {n: doc[n - 1].get_text().strip() for n in wanted}
    has = {n: t for n, t in texts.items() if len("".join(t.split())) >= TEXT_MIN}
    return has, [n for n in wanted if n not in has], count


def look_at(path, question: str | None = None, pages=None, see: bool = False) -> str:
    """Look at an image or PDF file with your own model: a scan, a photo, a receipt, a form, a screenshot, a chart.
    -> its answer (for several pages, one section per page). `question`: what to find out (default: transcribe all the
    text and describe the rest). `pages`: a PDF's or multi-page TIFF's pages to look at, from 1 (default: the first
    12). Each picture is a model call (~10-60 s). A PDF page that has a text layer comes back as its text, with no
    model call (see=True looks at the picture anyway: for a chart, a stamp, a signature, a layout)."""
    src = Path(str(path)).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"look_at(): no file {str(path)!r}")
    texts: dict[int, str] = {}
    if src.suffix.lower() == ".pdf" and not see:
        # (the bench's text-PDF lookalike: workers called look_at on an invoice with a text layer, a model call for what
        # reading the text gives exactly)
        texts, rest, count = _text_pages(src, pages)
        if texts and not rest:
            body = "\n\n".join(f"[Page {n} of {count}]\n{t[:8000]}" for n, t in texts.items())
            return f"{TEXT_LAYER}\n{body}"
        if texts:
            pages = rest
    shots, note = _look_pages(src, pages)
    ask = question.strip() if question and str(question).strip() else LOOK_QUESTION
    answers = [(f"page {n} (its text layer)", t[:8000]) for n, t in texts.items()]   # (the scanned pages follow)
    for label, shot in shots:
        # "right away": asked plainly, Qwen 3.8 thought for 8k tokens over a 2048 board (browser.look); told to read it off,
        # it answered in ~600
        answer = _call("look", shot, "Look at the image and answer right away - no deliberation or double-checking, just "
                       f"read it off. It is {label} from the file {src.name}: answer only from what it shows, exactly "
                       "(numbers, names, dates, amounts, labels), and say so where something can't be read.\n\n" + ask)
        answer = str(answer or "")
        if answer.startswith("(could not look at the image"):
            return (answer + "\nYour model could not take the picture. Tell the user that this model can't see images "
                    "(a model with vision would read it); ask them before installing OCR software.")
        answers.append((label, answer.strip()))
    if len(answers) == 1 and answers[0][0] == "the image":
        return answers[0][1]
    text = "\n\n".join(f"[{label[0].upper() + label[1:]}]\n{a}" for label, a in answers)
    return text + (f"\n\n{note}" if note else "")


def jev(state, questions: dict) -> dict:
    """Fast typed decisions (noul/choice/score) from the System One model."""
    return _call("jev", state, questions)


def mcp(tool: str, **arguments) -> str:
    """Call an MCP tool listed in your prompt: mcp("server.tool", arg=value)."""
    return _call("mcp", tool, arguments)


def mcp_find(query: str, server: str | None = None, n: int = 8) -> list:
    """MCP tools you may call that match `query` (one server's only, with `server`), each with how to call it with mcp()."""
    return _call("mcp_find", query, server, n)


def recall(query: str, k: int = 5) -> list:
    """Search ALL past conversations and remembered facts (not just what you were given);
    Jev keeps the snippets that match. -> ["[date persona] User: ... Assistant: ...", ...]"""
    return _call("recall", query, k)


def remember(fact: str) -> str:
    """Save a lasting fact about the user or their world for future conversations."""
    return _call("remember", fact)


def report_failure(what: str, detail: str = "") -> str:
    """Log something that went wrong so the harness can be improved: a tool or helper that misbehaved,
    an instruction or skill that was wrong, an approach that failed and why. Then carry on."""
    return _call("report_failure", str(what), str(detail))


_JOBS: dict = {}


def start_job(cmd: str, cwd: str | None = None) -> str:
    """Run a long command (build, install, training, test suite) in the background; returns an id
    for job_status()/job_wait(). Output goes to .jobs/<id>.log in your working directory."""
    import subprocess
    import time
    jid = f"j{len(_JOBS) + 1}"
    log = Path(".jobs") / f"{jid}.log"
    log.parent.mkdir(exist_ok=True)
    fh = open(log, "w", encoding="utf-8", errors="replace")  # noqa: SIM115 - the job owns it
    proc = subprocess.Popen(cmd, shell=True, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    _JOBS[jid] = {"proc": proc, "log": log, "fh": fh, "cmd": cmd, "started": time.time()}
    return jid


def job_status(jid: str) -> dict:
    import time
    j = _JOBS[jid]
    code = j["proc"].poll()
    out = j["log"].read_text(encoding="utf-8", errors="replace") if j["log"].exists() else ""
    return {"id": jid, "cmd": j["cmd"], "running": code is None, "code": code,
            "seconds": round(time.time() - j["started"], 1), "out": out[-2000:]}


def job_wait(jid: str, timeout: float | None = None) -> dict:
    """Wait for a job to finish (or until `timeout` seconds); returns job_status()."""
    import subprocess
    try:
        _JOBS[jid]["proc"].wait(timeout)
    except subprocess.TimeoutExpired:
        pass
    return job_status(jid)


def _stop_jobs() -> None:
    for j in _JOBS.values():
        if j["proc"].poll() is None:
            j["proc"].kill()


def ask_user(question: str, options: list | None = None, secret: bool = False) -> str:
    """Ask the user something only they can answer and wait for the reply, keeping all your
    state (variables, an open browser page). options: short choices shown as buttons.
    secret=True (a password, an API key): the answer is typed hidden and never shown in the
    transcript; pass it straight to the code that uses it, and don't print or save it."""
    return _call("ask_user", question, options, secret=secret)


def ask_location(why: str) -> dict:
    """Ask for where the user is right now, saying why. They choose: their phone or browser sends its position when they
    tap Share, and nothing is sent otherwise. Returns {"shared": True, "lat", "lon", "accuracy_m"}, or {"shared": True,
    "place": "what they typed"}, or {"shared": False, "why": "..."}: then carry on without it, and don't ask again."""
    return _call("ask_location", str(why))


def say(text: str = "", files: list | str | None = None) -> str:
    """Tell the user something now, while you keep working: the answer to a question they sent while you work, or a
    short heads-up. It reaches their chat at once; the task goes on. Not for the final answer (that is final()).
    files: a path or a list of paths, sent into the chat with the message so the user can open them now - a draft, a
    finished part, a song to listen to while you make the next one."""
    wanted = [files] if isinstance(files, (str, os.PathLike)) else list(files or [])
    paths = [_resolve_artifact(f) for f in wanted]
    missing = [str(f) for f, p in zip(wanted, paths) if not Path(p).is_file()]
    sent = [p for p in paths if Path(p).is_file()]
    if str(text).strip() or sent:
        _call("say", str(text), sent)
    if missing:
        return f"(told the user, but no such file: {', '.join(missing)})"
    return f"(told the user, with {len(sent)} file{'s' if len(sent) != 1 else ''})" if sent else "(told the user)"


def team_say(text: str = "", files: list | str | None = None) -> str:
    """In a Blueprint team: a short note on the team's board, read by the assistants working at the same time as you
    before their next step. For what their part has to match. files: files in the team folder you are working on."""
    names = [files] if isinstance(files, (str, os.PathLike)) else list(files or [])
    return _call("team_say", str(text), [str(f) for f in names])


def request(persona: str, task: str, inputs: list | None = None) -> dict:
    """Hand a sub-task to another assistant and wait. Returns {status, answer, artifacts}."""
    return _call("request", persona, task, inputs or [])


def request_async(persona: str, task: str, inputs: list | None = None) -> str:
    """Start a sub-task without waiting; returns a handle for wait(). Several run in parallel."""
    return _call("request_async", persona, task, inputs or [])


def wait(handles, timeout: float | None = None):
    """Wait for one handle (-> result dict) or a list (-> list of dicts, same order).
    With a timeout, unfinished ones come back as {"status": "running"}."""
    return _call("wait", handles, timeout)


def request_all(jobs: list) -> list:
    """Run several hand-offs in parallel and wait for all:
    request_all([("front_end_designer", brief), ("comfyui_manager", brief2, [path])])"""
    return wait([request_async(*job) for job in jobs])


def save_artifact(name: str, data=None, path: str | None = None) -> str:
    """Save bytes/str/JSON-able data, or copy a file, into the shared artifact store."""
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    if path is None and isinstance(data, str) and "\n" not in data and 0 < len(data) < 260 and Path(data).is_file():
        # save_artifact("planets.csv", "planets.csv") means that file: saving its name as the content handed
        # the user an 11-byte file reading "planets.csv" while the real CSV sat in the working dir (live)
        path = data
    dest = ARTIFACTS / Path(name).name
    if path is not None and not dest.suffix and Path(path).suffix:
        dest = dest.with_suffix(Path(path).suffix)  # keep ".html" etc. so the file opens
    if path is not None:
        shutil.copyfile(path, dest)
        _note_origin(dest, Path(path))
    elif isinstance(data, bytes):
        dest.write_bytes(data)
    elif isinstance(data, str):
        dest.write_text(data, encoding="utf-8")
    else:
        dest.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return str(dest)


def load_artifact(ref: str, binary: bool = False):
    p = Path(ref)
    if not p.is_absolute():
        p = ARTIFACTS / ref
    return p.read_bytes() if binary else p.read_text(encoding="utf-8", errors="replace")


def list_artifacts() -> list[str]:
    return sorted(str(p) for p in ARTIFACTS.glob("*")) if ARTIFACTS.exists() else []


_FINAL: dict | None = None


def _links_nearby(p: Path) -> bool:
    """A web page that names files beside it (src="vendor/three.js"), not only addresses."""
    if p.suffix.lower() not in (".html", ".htm") or not p.is_file():
        return False
    try:
        text = p.read_bytes()[:2_000_000].decode("utf-8", errors="replace")
    except OSError:
        return False
    return bool(re.search(r"""(?:src|href)\s*=\s*["'](?![a-z]+:|//|/|#|["'])""", text, re.I))


def _note_origin(dest: Path, src: Path) -> None:
    """Where a stored web page was made, so the panel can open it there: its neighbours, and whatever its scripts load, are
    beside it (jevh/web/preview.py origin_of). Only a note: the store's file is still the page."""
    if dest.suffix.lower() in (".html", ".htm") and src.resolve() != dest.resolve():
        with contextlib.suppress(OSError):
            (ARTIFACTS / ".origins").mkdir(exist_ok=True)
            (ARTIFACTS / ".origins" / dest.name).write_text(str(src.resolve()), encoding="utf-8")


def _into_store(p: Path) -> str:
    """A file named by its full path -> its place in the artifact store, the only place the Artifacts panel lists and the
    dashboard may open. (Live, flag #20: a turn's worker listed its videos in an earlier turn's folder and in Downloads,
    and the panel stayed empty for the whole session.) Linked, not copied, where it can be: a video can be hundreds of MB.
    Another file of the same name gets its own name, and a path that is no file is left for the final() gate to report."""
    src = p.resolve()
    if not src.is_file() or src.is_relative_to(ARTIFACTS):
        return str(p)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    dest, n = ARTIFACTS / src.name, 2
    while dest.exists() and not filecmp.cmp(src, dest):
        dest, n = ARTIFACTS / f"{src.stem}-{n}{src.suffix}", n + 1
    if not dest.exists():
        try:
            os.link(src, dest)
        except OSError:   # another drive, or a file system without links
            shutil.copyfile(src, dest)
    _note_origin(dest, src)
    return str(dest)


def _resolve_artifact(a) -> str:
    """Workers often list a deliverable by the bare name they saved it under ("page.html"):
    point that at the artifact store, or copy a file from the working dir into it. (Seen live:
    the final() gate sent correct work back twice because "page.html" wasn't found as given.)"""
    p = Path(str(a))
    if p.is_absolute():
        stored = _into_store(p)
        # a page with local links is judged and opened where its neighbours are (live: index.html's ../reports/q1.md, sent
        # back by the final() gate once only the page had moved); the panel has its copy
        return str(p) if _links_nearby(p) else stored
    if (ARTIFACTS / p).exists():
        return str((ARTIFACTS / p).resolve())
    if p.exists():
        return save_artifact(p.name, path=str(p))
    return str(p)


def _artifact_list(value) -> list:
    """final(artifacts=...) takes a list or one string of paths: flag 21 (live, the worker typed
    "C:\\a.md, C:\\b.pdf" as one string, so the loop read it one character at a time and the final() gate
    refused the answer over "C", ":" and "U" not existing). A string that is itself a path is one artifact,
    otherwise it is cut on commas, semicolons and newlines; quotes and spaces are stripped."""
    if isinstance(value, (str, os.PathLike)):
        if Path(str(value)).exists():
            return [value]
        parts = [x.strip(" \t\r\"'") for x in re.split(r"[,;\n]+", str(value))]
        return [x for x in parts if x]
    return list(value or [])


def final(answer: str | None = None, artifacts: list | str | None = None, answer_var: str | None = None,
          worth_a_skill: bool = False) -> str:
    """Finish the task. `answer` goes back to whoever asked (user or another assistant);
    answer_var="name" hands over that REPL variable instead (as the final tool's answer_var does).
    worth_a_skill=True: this work uncovered a procedure worth a written guide for a future, different request."""
    global _FINAL
    if answer is None and answer_var:
        # the tool's argument written in code (live: final(answer_var="summary") raised TypeError,
        # so a worker's last-step report never arrived)
        if answer_var not in G:
            raise NameError(f"answer_var={answer_var!r}: no such variable in the REPL")
        answer = G[answer_var]
    if answer is None:
        raise TypeError("final() needs the answer: final(text) or final(answer_var='name')")
    proj = sys.modules.get("jevh.tools.project")
    changed = proj.changed() if proj is not None and getattr(proj, "root", None) else []
    if not isinstance(answer, str):   # a computed list / dict / grid goes back as JSON, not Python's repr
        try:
            answer = json.dumps(answer)
        except (TypeError, ValueError):
            answer = str(answer)
    _FINAL = {"answer": answer, "artifacts": [_resolve_artifact(a) for a in _artifact_list(artifacts)],
              "changed": changed, "worth_a_skill": str(worth_a_skill).strip().lower() in ("true", "1", "yes")}
    return "[final answer recorded]"


G: dict = {"__name__": "__main__", "ctx": {}, "peek": peek, "llm_query": llm_query, "jev": jev,
           "request": request, "request_async": request_async, "wait": wait, "request_all": request_all,
           "save_artifact": save_artifact, "load_artifact": load_artifact,
           "list_artifacts": list_artifacts, "final": final, "mcp": mcp, "mcp_find": mcp_find, "recall": recall,
           "remember": remember, "ask_user": ask_user, "ask_location": ask_location, "say": say, "team_say": team_say, "start_job": start_job,
           "job_status": job_status,
           "job_wait": job_wait, "need_minutes": need_minutes, "report_failure": report_failure, "look_at": look_at}
_BUILTINS = set(G)   # the harness's own helpers: never snapshotted (they come back with the REPL)


# Source of every top-level import / def / class the worker ran: functions and modules can't be
# pickled without dill, so a snapshot re-creates them from source instead (Prime Agent keeps REPL
# state across a resume with dill; this does the same with only the standard library).
IMPORTS: dict[str, None] = {}
DEFS: dict[str, str] = {}
MAX_VAR_BYTES = 16 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 128 * 1024 * 1024   # all variables together; past it, the rest are named as not saved


class _TooBig(Exception):
    """A value's pickle passed its cap: stop serializing it."""


class _Capped:
    """A pickle's destination that refuses to grow past `cap` bytes. A snapshot is taken after every step: pickling a
    2 GB frame in full only to drop it for being over MAX_VAR_BYTES held a second copy in memory and could outlast the
    snapshot's time limit, and a snapshot that times out restarts the REPL, losing every variable it was meant to keep."""

    def __init__(self, cap: int):
        self.cap, self.buf = cap, bytearray()

    def write(self, data) -> int:
        n = memoryview(data).nbytes
        if len(self.buf) + n > self.cap:
            raise _TooBig
        self.buf += data
        return n


def _dumps(ser, value, cap: int) -> bytes:
    """`ser.dumps(value)` (the serializer's own default protocol), or _TooBig as soon as it passes `cap` bytes."""
    out = _Capped(cap)
    ser.Pickler(out).dump(value)
    return bytes(out.buf)


def _remember_defs(code: str, tree: ast.Module) -> None:
    for node in tree.body:
        src = ast.get_source_segment(code, node)
        if not src:
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            IMPORTS[src] = None
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            DEFS[node.name] = src


def _serializer():
    try:
        import dill  # saves functions and lambdas too, when installed
        return dill, "dill"
    except ImportError:
        return pickle, "pickle"


def _user_names() -> list[str]:
    return [n for n, v in G.items() if not n.startswith("_") and n not in _BUILTINS and n != "ctx"
            and not isinstance(v, types.ModuleType)]


def snapshot(path: str) -> dict:
    """Write the worker's variables (plus import/def sources) to `path`, atomically."""
    ser, kind = _serializer()
    values, skipped, total = {}, [], 0
    for name in _user_names():
        v = G[name]
        if name in DEFS and (callable(v) or isinstance(v, type)) and kind == "pickle":
            continue   # re-created from source
        try:
            blob = _dumps(ser, v, min(MAX_VAR_BYTES, MAX_SNAPSHOT_BYTES - total))
        except Exception:  # noqa: BLE001 - too big (_TooBig), open files, generators, sockets...
            skipped.append(name)
            continue
        values[name] = blob
        total += len(blob)
    defs = {n: s for n, s in DEFS.items() if n in G}
    data = {"version": 1, "serializer": kind, "imports": list(IMPORTS), "defs": defs, "values": values,
            "skipped": skipped}
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(data, f)
    os.replace(tmp, path)
    return {"saved": sorted(values), "defs": sorted(defs), "skipped": skipped}


def restore(path: str) -> dict:
    """Bring back a snapshot: imports, then defs, then values. Each part independently."""
    if not os.path.exists(path):
        return {"restored": [], "defs": [], "failed": [], "reason": "no snapshot"}
    with open(path, "rb") as f:
        data = pickle.load(f)
    ser, kind = _serializer()
    for src in data.get("imports", []):
        try:
            exec(src, G)
            IMPORTS[src] = None
        except Exception:  # noqa: BLE001
            pass
    defs, failed = [], []
    for name, src in data.get("defs", {}).items():
        try:
            exec(src, G)
            DEFS[name] = src
            defs.append(name)
        except Exception:  # noqa: BLE001
            failed.append(name)
    restored = []
    loader = ser if data.get("serializer") == kind or kind == "dill" else pickle
    for name, blob in data.get("values", {}).items():
        try:
            G[name] = loader.loads(blob)
            restored.append(name)
        except Exception:  # noqa: BLE001
            failed.append(name)
    return {"restored": sorted(restored), "defs": sorted(defs), "failed": failed + data.get("skipped", [])}


# Secrets whose format is unmistakable never go back to the model in a cell's output: a page the worker reads
# can show one (Google's "OAuth client created" dialog, live 2026-10-02), and what a cell prints lands in the
# work log, events and memory. The code that holds the value still has it; only what is printed is cut.
SECRET_FORMS = re.compile("|".join([
    r"GOCSPX-[A-Za-z0-9_-]{16,}",                                   # a Google OAuth client secret
    r"xox[abprs]-[A-Za-z0-9-]{20,}",                                # Slack tokens
    r"gh[pousr]_[A-Za-z0-9]{30,}", r"github_pat_[A-Za-z0-9_]{40,}",  # GitHub tokens
    r"\bAKIA[0-9A-Z]{16}\b",                                        # an AWS access key id
    r"\b[sr]k_live_[A-Za-z0-9]{20,}",                               # Stripe live keys
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----",
]))


def scrub_secrets(text: str) -> str:
    return SECRET_FORMS.sub("[secret hidden]", text)


def _exec(code: str) -> tuple[str, bool]:
    buf = io.StringIO()
    error = False
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            tree = ast.parse(code, "<cell>", "exec")
            _remember_defs(code, tree)
            last = tree.body[-1] if tree.body and isinstance(tree.body[-1], ast.Expr) else None
            if last is not None:
                tree.body = tree.body[:-1]
            exec(compile(tree, "<cell>", "exec"), G)
            if last is not None:
                value = eval(compile(ast.Expression(last.value), "<cell>", "eval"), G)
                if value is not None:
                    print(repr(value))
        except SystemExit:
            print("[exit() ignored; use final() to finish]")
        except BaseException:  # noqa: BLE001 - report everything to the model
            error = True
            etype, evalue, tb = sys.exc_info()
            frames = [f for f in traceback.extract_tb(tb) if f.filename == "<cell>"]
            lines = traceback.format_list(frames[-3:]) + traceback.format_exception_only(etype, evalue)
            print("".join(lines).rstrip())
            # an OCR package missing, or pytesseract without its Tesseract program: the worker's own model can read it
            missing = getattr(evalue, "name", None) if isinstance(evalue, ImportError) else None
            if (missing and missing.split(".")[0].lower() in OCR_MODULES) or etype.__name__ == "TesseractNotFoundError":
                print(NO_OCR_HINT)
    return buf.getvalue(), error


def main() -> None:
    global _FINAL
    _watch_waits()
    _send({"type": "ready"})
    while True:
        msg = _recv()
        op = msg.get("op")
        if op == "init":
            out, err = [], False
            for alias, module in (msg.get("tools") or {}).items():
                try:
                    G[alias] = importlib.import_module(module)
                    sys.modules.setdefault(alias, G[alias])  # so `import comfy` works too
                    if hasattr(G[alias], "_host"):   # a tool that asks the harness (browser.look -> the model)
                        G[alias]._host = _call
                except Exception as e:  # noqa: BLE001
                    out.append(f"tool {alias} ({module}) failed to import: {e}")
                    err = True
            _send({"type": "result", "output": "\n".join(out), "error": err, "final": None})
        elif op == "set":
            G[msg["name"]] = msg.get("value")
            _send({"type": "result", "output": "", "error": False, "final": None})
        elif op in ("snapshot", "restore"):
            try:
                info = (snapshot if op == "snapshot" else restore)(msg["path"])
                _send({"type": "result", "output": json.dumps(info), "error": False, "final": None})
            except Exception as e:  # noqa: BLE001 - a snapshot is a convenience
                _send({"type": "result", "output": json.dumps({"error": f"{type(e).__name__}: {e}"}),
                       "error": True, "final": None})
        elif op == "exec":
            _FINAL = None
            dec = sys.modules.get("jevh.decide")
            before = dict(dec.TOTALS) if dec else None
            output, error = _exec(msg.get("code", ""))
            usage = None
            if dec and before is not None and dec.TOTALS["calls"] > before["calls"]:
                usage = {k: dec.TOTALS[k] - before[k] for k in before}  # tools' own Jev calls (browser, web, ...)
            _send({"type": "result", "output": scrub_secrets(output), "error": error, "final": _FINAL, "usage": usage})
        else:
            _send({"type": "result", "output": f"unknown op {op!r}", "error": True, "final": None})


if __name__ == "__main__":
    import atexit
    atexit.register(_stop_jobs)  # the REPL ending ends its jobs (a stop kills the whole process tree anyway)
    main()
