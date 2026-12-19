"""Chat with the assistant (the jev-harness dashboard on this computer) from Telegram, the way Hermes Agent's Telegram gateway works.

    TELEGRAM_BOT_TOKEN=... TELEGRAM_ALLOWED_CHATS=<chat id>[,<chat id>] python mac/telegram_bridge.py

It runs beside the dashboard (http://127.0.0.1:8740) and goes through its own API, so a Telegram conversation is the same
conversation the dashboard shows:
  - a message from an allowed chat is sent to /api/chat (while a turn runs, the dashboard adds it to the task or queues it,
    as when you type in the dashboard); the answer comes back as a reply when the turn ends
  - a question the assistant asks during a task (ask_user) is sent to the chat, its options as buttons; the next message
    answers it (/api/answer). A question marked secret (a password, a key) is NOT asked over Telegram: answer it in the dashboard
  - /new starts a new conversation, /stop stops the running task, /status says whether one is running
  - a photo or a file is uploaded and sent with its caption (the dashboard's attach button does the same)
  - the files a turn made (its artifacts) are sent back after the answer: pictures as photos, the rest as documents
Only chats in TELEGRAM_ALLOWED_CHATS are answered: the assistant can run code on this Mac. Messages from anyone else are
dropped and logged with their chat id. Settings come from the environment or ~/.jevh/telegram.env (KEY=value lines).
Stdlib only.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

DASH = os.environ.get("JEVH_DASHBOARD", "http://127.0.0.1:8740").rstrip("/")
ENV_FILE = Path(os.environ.get("JEVH_TELEGRAM_ENV", Path.home() / ".jevh" / "telegram.env"))
NAME = os.environ.get("TELEGRAM_ASSISTANT_NAME", "your assistant")   # (set in telegram.env)
REMINDERS = Path(os.environ.get("JEVH_REMINDERS", Path.home() / ".jevh" / "reminders.json"))
MAX_MSG = 4000          # Telegram's limit is 4096 characters a message
SESSIONS = Path(os.environ.get("JEVH_SESSIONS", Path.home() / ".jevh" / "workspace" / "sessions"))   # files sent from here only
MAX_FILES = 10          # a turn's files sent back, at most
MAX_FILE = 50_000_000   # Telegram's bot upload limit
MAX_PHOTO = 10_000_000  # ...and for a photo (bigger pictures go as documents)
PHOTO_TYPES = {".png", ".jpg", ".jpeg", ".webp"}


def log(*a) -> None:
    print(time.strftime("%F %T"), *a, flush=True)


def load_env() -> None:
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# ------------------------------------------------------------------------------------------ Telegram
class Telegram:
    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.files = f"https://api.telegram.org/file/bot{token}/"

    @staticmethod
    def retrying(fn, tries: int = 4):
        """fn() again after a dropped connection (Errno 54 "Connection reset by peer" is common on this line: up to
        ~400 a day, and a reset during a send lost the message). Waits 2, 5, 10 s. Telegram's own refusals (bad
        request, file too big) are not retried."""
        for i in range(tries):
            try:
                return fn()
            except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
                if isinstance(e, urllib.error.HTTPError) or i == tries - 1:
                    raise
                log(f"telegram dropped the connection ({e}); trying again")
                time.sleep((2, 5, 10)[i])

    def call(self, method: str, timeout: float = 70, **params):
        """`timeout` is this request's HTTP timeout; Telegram's own long-poll `timeout` goes in as `poll_timeout`."""
        if "poll_timeout" in params:
            params["timeout"] = params.pop("poll_timeout")
        data = json.dumps({k: v for k, v in params.items() if v is not None}).encode()
        req = urllib.request.Request(self.base + method, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.load(r)
        if not out.get("ok"):
            raise RuntimeError(f"telegram {method}: {out.get('description')}")
        return out["result"]

    def send(self, chat: int, text: str, options: list[str] | None = None) -> None:
        text = text.strip() or "(no answer)"
        parts = [text[i:i + MAX_MSG] for i in range(0, len(text), MAX_MSG)]
        for i, part in enumerate(parts):
            markup = None
            if options and i == len(parts) - 1:
                markup = {"keyboard": [[{"text": o}] for o in options[:12]], "one_time_keyboard": True,
                          "resize_keyboard": True}
            else:
                markup = {"remove_keyboard": True}
            try:
                self.retrying(lambda: self.call("sendMessage", chat_id=chat, text=part, reply_markup=markup,
                                                timeout=30))
            except Exception as e:  # noqa: BLE001 - one lost message must not stop the bridge
                log("send failed:", e)

    def send_file(self, chat: int, path: Path) -> None:
        """Upload one file: a picture as a photo (shown inline), anything else as a document (sent as is)."""
        data = path.read_bytes()
        photo = path.suffix.lower() in PHOTO_TYPES and len(data) <= MAX_PHOTO
        method, field = ("sendPhoto", "photo") if photo else ("sendDocument", "document")
        boundary = uuid.uuid4().hex
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        name = path.name.replace('"', "")
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{name}\"\r\n"
                f"Content-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(self.base + method, data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        def post():
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.load(r)
        out = self.retrying(post)
        if not out.get("ok"):
            raise RuntimeError(f"telegram {method}: {out.get('description')}")

    def send_files(self, chat: int, paths: list) -> None:
        """A turn's files, uploaded one by one. Only files in the sessions folder (as the dashboard's /api/file) and
        under Telegram's 50 MB bot limit; the rest are named in a message instead."""
        root = SESSIONS.resolve()
        skipped = []
        for raw in paths:
            p = Path(str(raw)).expanduser()
            try:
                p = p.resolve()
                if not p.is_file() or not p.is_relative_to(root):
                    raise ValueError("not a session file")
                if p.stat().st_size > MAX_FILE:
                    raise ValueError(f"{p.stat().st_size / 1e6:.0f} MB, over Telegram's 50 MB limit")
                self.send_file(chat, p)
            except Exception as e:  # noqa: BLE001 - one file that won't go must not stop the others
                log("file not sent:", raw, e)
                skipped.append(f"{p.name} ({e})" if isinstance(e, ValueError) else p.name)
        if skipped:
            self.send(chat, "These files couldn't be sent here (open them in the dashboard): " + ", ".join(skipped))

    def typing(self, chat: int) -> None:
        try:
            self.call("sendChatAction", chat_id=chat, action="typing", timeout=10)
        except Exception:  # noqa: BLE001
            pass

    def download(self, file_id: str) -> tuple[str, bytes]:
        f = self.call("getFile", file_id=file_id, timeout=30)
        path = f["file_path"]
        with urllib.request.urlopen(self.files + path, timeout=120) as r:
            return Path(path).name, r.read()


# ------------------------------------------------------------------------------------------ the dashboard
class Dashboard:
    def __init__(self):
        self.token = ""

    def refresh_token(self) -> None:
        with urllib.request.urlopen(DASH + "/", timeout=20) as r:
            m = re.search(r'const TOKEN = "([^"]+)"', r.read().decode("utf-8", "replace"))
        if not m:
            raise RuntimeError("no API token in the dashboard's page")
        self.token = m.group(1)

    def request(self, method: str, path: str, body=None, raw: bytes | None = None, retry: bool = True):
        if not self.token:
            self.refresh_token()
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        headers = {"X-Jevh-Token": self.token, "Content-Type": "application/octet-stream" if raw is not None
                   else "application/json"}
        req = urllib.request.Request(DASH + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 403 and retry:      # the dashboard restarted: a new token
                self.refresh_token()
                return self.request(method, path, body, raw, retry=False)
            detail = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"{path}: HTTP {e.code} {detail}") from None

    def events(self, since: int):
        """Yields the dashboard's events (Server-Sent Events) after `since`; returns when the stream ends."""
        if not self.token:
            self.refresh_token()
        req = urllib.request.Request(f"{DASH}/api/events?since={since}&token={urllib.parse.quote(self.token)}")
        try:
            r = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            if e.code == 403:                # the dashboard restarted: a new token for the next try (follow_events)
                self.token = ""
            raise
        with r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data:"):
                    yield json.loads(line[5:])


# ------------------------------------------------------------------------------------------ the bridge
class Bridge:
    def __init__(self, tg: Telegram, dash: Dashboard, allowed: set[int]):
        self.tg, self.dash, self.allowed = tg, dash, allowed
        self.lock = threading.Lock()
        self.turn_chat: dict[int, int] = {}       # dashboard turn id -> the chat that started it
        self.last_chat: int | None = None         # where questions and queued answers go
        self.pending: dict[int, dict] = {}        # chat -> the question waiting for its answer
        self.running: set[int] = set()            # chats with a turn running (for the typing indicator)

    # -- Telegram -> the dashboard
    def on_message(self, msg: dict) -> None:
        chat = msg["chat"]["id"]
        if chat not in self.allowed:
            log(f"ignored a message from chat {chat} ({msg['chat'].get('username') or msg['chat'].get('first_name')}): "
                "not in TELEGRAM_ALLOWED_CHATS")
            return
        self.last_chat = chat
        text = (msg.get("text") or msg.get("caption") or "").strip()
        files = []
        try:
            for key in ("document", "photo", "video", "audio", "voice"):
                if key in msg:
                    item = msg[key][-1] if key == "photo" else msg[key]
                    name, data = self.tg.download(item["file_id"])
                    name = item.get("file_name") or name
                    up = self.dash.request("POST", "/api/upload?name=" + urllib.parse.quote(name), raw=data)
                    files.append(up["path"])          # (/api/chat takes this session's uploads by their path)
        except Exception as e:  # noqa: BLE001
            self.tg.send(chat, f"I couldn't take that file: {e}")
            return
        if not text and not files:
            return
        if text in ("/start", "/help"):
            self.tg.send(chat, f"Hi, I'm {NAME}. Send me anything. /new starts a new conversation, /stop stops the "
                               "running task, /status says whether I'm working on something.")
            return
        if text == "/new":
            try:
                self.dash.request("POST", "/api/reset", {})
                self.tg.send(chat, "New conversation started.")
            except Exception as e:  # noqa: BLE001
                self.tg.send(chat, f"Not now: {e}")
            return
        if text == "/status":
            self.tg.send(chat, "Working on something." if self.running else "Idle.")
            return
        q = self.pending.pop(chat, None)
        if q and not files:
            try:
                self.dash.request("POST", "/api/answer", {"id": q["id"], "answer": text})
                self.tg.typing(chat)
            except Exception as e:  # noqa: BLE001
                self.tg.send(chat, f"That question isn't waiting any more ({e}); sending it as a new message.")
                self.chat(chat, text, files)
            return
        if text == "/stop":
            text = "/stop"
        self.chat(chat, text, files)

    def chat(self, chat: int, text: str, files: list) -> None:
        try:
            res = self.dash.request("POST", "/api/chat", {"message": text, "files": files or None})
        except Exception as e:  # noqa: BLE001
            self.tg.send(chat, f"{NAME} isn't answering right now ({e}). It restarts by itself; try again in a few minutes.")
            return
        if "turn" in res:
            with self.lock:
                self.turn_chat[res["turn"]["id"]] = chat
                self.running.add(chat)
            self.tg.typing(chat)
        else:
            out = res.get("interjected") or {}
            what = {"queued": "Queued: I'll do it after the current task.",
                    "status": out.get("answer") or out.get("text") or "Still working on it."}.get(out.get("outcome"))
            if what:
                self.tg.send(chat, what)

    # -- the dashboard -> Telegram
    def on_event(self, e: dict) -> None:
        kind, data = e.get("kind"), e.get("data") or {}
        if kind in ("turn_done", "turn_error"):
            t = data.get("turn") or {}
            if t.get("restored"):
                return
            with self.lock:
                chat = self.turn_chat.pop(t.get("id"), None)
                if chat is not None:
                    self.running.discard(chat)
            if chat is None:
                return                              # a turn typed in the dashboard: it is answered there
            answer = t.get("answer") or ""
            if t.get("status") == "cancelled":
                answer = (answer + "\n\n(stopped)").strip()
            arts = [str(a.get("path") if isinstance(a, dict) else a) for a in (t.get("artifacts") or [])][:MAX_FILES]
            self.tg.send(chat, answer)
            if arts:
                self.tg.send_files(chat, arts)
        elif kind == "question":
            q = data.get("question") or {}
            with self.lock:
                chat = self.turn_chat.get(e.get("turn")) or None
            if chat is None:
                return
            if q.get("secret"):
                self.tg.send(chat, f"{q.get('question')}\n\nThat one is private (a password or key): please answer it "
                                   "in the dashboard on the Mac, not here.")
                return
            self.pending[chat] = q
            self.tg.send(chat, q.get("question") or "?", q.get("options") or None)
        elif kind == "calendar_done":
            self.on_calendar_done(data)
        elif kind in ("question_timeout", "answered"):
            q = data.get("question") or {}
            for c, p in list(self.pending.items()):
                if p.get("id") == q.get("id"):
                    self.pending.pop(c, None)

    def follow_events(self) -> None:
        since, started = 0, time.time()
        while True:
            try:
                for e in self.dash.events(since):
                    if e.get("seq", 0) < since:            # (the dashboard restarted: its numbers start again)
                        since = 0
                    since = max(since, e.get("seq", 0))
                    if e.get("ts", 0) >= started:          # (the backlog from before the bridge ran was answered then)
                        self.on_event(e)
            except Exception as ex:  # noqa: BLE001 - the dashboard restarted or the stream timed out: reconnect
                if "timed out" not in str(ex):
                    log("events:", ex)
                    since = 0
                    started = time.time()
                    time.sleep(5)

    # -- scheduled things: the assistant's calendar tasks (their answers) and fixed-text reminders (~/.jevh/reminders.json)
    def home_chat(self) -> int:
        return self.last_chat or sorted(self.allowed)[0]

    def on_calendar_done(self, data: dict) -> None:
        if data.get("status") not in ("ok", "error"):
            return                                   # missed, skipped, cancelled: nothing to tell
        answer = data.get("answer") or ""
        try:
            runs = self.dash.request("GET", f"/api/calendar/runs?id={int(data['id'])}&limit=1").get("runs") or []
            if runs:
                answer = runs[0].get("answer") or runs[0].get("error") or answer
        except Exception as e:  # noqa: BLE001 - the 200 characters the event carries, then
            log("calendar run:", e)
        head = f"⏰ {data.get('task')}" + (" (failed)" if data.get("status") == "error" else "")
        self.tg.send(self.home_chat(), f"{head}\n\n{answer or data.get('error') or '(no answer)'}")

    def reminders(self) -> None:
        """Sends each reminder in REMINDERS when its cron time comes (checked every 20 s; one missed by more than 10 minutes,
        the Mac being off or asleep, is not sent late). The file is reread every minute, so edits apply without a restart."""
        from jevh.calendar import DAYS, RepeatExpr
        state_file = Path.home() / ".jevh" / "workspace" / "reminders_state.json"
        try:
            last = json.loads(state_file.read_text())
        except (OSError, ValueError):
            last = {}
        items, loaded = [], 0.0
        while True:
            now = time.time()
            if now - loaded > 60:
                try:
                    items = json.loads(REMINDERS.read_text()).get("reminders", []) if REMINDERS.exists() else []
                except (OSError, ValueError) as e:
                    log("reminders file:", e)
                loaded = now
            for r in items:
                name = r.get("name") or r.get("schedule")
                try:
                    expr = RepeatExpr(r["schedule"])
                except Exception as e:  # noqa: BLE001
                    log(f"reminder {name!r}: bad schedule: {e}")
                    continue
                due = expr.next_after(last.get(name, now - 60) )   # the first time after the last one sent
                if due > now:
                    continue
                last[name] = now
                state_file.write_text(json.dumps(last))
                if now - due > 600:
                    log(f"reminder {name!r}: due {time.strftime('%F %T', time.localtime(due))}, missed (not sent late)")
                    continue
                text = r.get("message") or (r.get("by_weekday") or {}).get(DAYS[(time.localtime(due).tm_wday + 1) % 7], "")
                if text:
                    log(f"reminder {name!r}: sent")
                    self.tg.send(self.home_chat(), text)
            time.sleep(20)

    def keep_typing(self) -> None:
        while True:
            for chat in list(self.running):
                self.tg.typing(chat)
            time.sleep(4.5)

    def poll(self) -> None:
        offset = None
        while True:
            try:
                updates = self.tg.call("getUpdates", offset=offset, poll_timeout=60, timeout=75,
                                       allowed_updates=["message"])
            except Exception as e:  # noqa: BLE001
                log("telegram:", e)
                time.sleep(10)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                if "message" in u:
                    try:
                        self.on_message(u["message"])
                    except Exception as e:  # noqa: BLE001
                        log("message:", e)


def main() -> int:
    load_env()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    allowed = {int(x) for x in re.split(r"[,\s]+", os.environ.get("TELEGRAM_ALLOWED_CHATS", "")) if x.strip()}
    if not token or not allowed:
        print("set TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_CHATS (in the environment or " f"{ENV_FILE})", file=sys.stderr)
        return 2
    tg = Telegram(token)
    me = tg.call("getMe", timeout=30)
    log(f"bot @{me.get('username')} answering chats {sorted(allowed)}; dashboard {DASH}")
    bridge = Bridge(tg, Dashboard(), allowed)
    threading.Thread(target=bridge.follow_events, name="events", daemon=True).start()
    threading.Thread(target=bridge.keep_typing, name="typing", daemon=True).start()
    threading.Thread(target=bridge.reminders, name="reminders", daemon=True).start()
    bridge.poll()
    return 0


if __name__ == "__main__":
    sys.exit(main())
