"""What the orb's chat shows and does, without a screen: the text being typed in the bar, and the speech bubble's content
(waiting, a reply, a question, an error, a note) as the conversation changes. jevh/orb.py draws it (jevh/orb_chat_art.py)
and feeds it keys, clicks and the conversation's state, which the app's hidden chat page reports (jevh/web/static/orb.html,
`update`, from the hub's /api/orb: jevh/web/server.py orb_view).

A message sent from the bar is followed to its own answer. The hub does not always make a new turn of it: sent while a
turn runs it may be added to that turn, queued as the next one, answered on the side as a question about progress, or
stop the turn (jevh/orchestrator.py interject). What the hub did comes back from the send (`delivered`), and the bubble
says so; the reply shown is the one to that message, never just the newest turn's. (Showing the newest turn's answer
was why the bubble so often answered something else: the turn that ran while you typed, an old session's last turn after
loading one, turn ids that start again after a new session.)
"""
from __future__ import annotations

import time

ENTER, BACKSPACE, ESC, CTRL_V, CTRL_A, CTRL_BACKSPACE = 13, 8, 27, 22, 1, 127
VK_LEFT, VK_RIGHT, VK_HOME, VK_END, VK_DELETE, VK_UP, VK_DOWN = 0x25, 0x27, 0x24, 0x23, 0x2E, 0x26, 0x28
DONE = ("done", "cancelled", "error")


def _who(persona: str | None) -> str:
    return (persona or "").replace("_", " ").strip()


def turn_bubble(t: dict) -> dict:
    """The bubble for a finished turn: its answer, its error, or that it was stopped."""
    status, answer = t.get("status"), (t.get("answer") or "").strip()
    base = {"you": t.get("message"), "persona": t.get("persona"), "id": t.get("id"), "seconds": t.get("seconds")}
    if status == "error":
        return {**base, "kind": "error", "label": "Something went wrong", "text": answer or "The turn failed."}
    if status == "cancelled" and not answer:
        return {**base, "kind": "note", "label": "Stopped", "text": "The task was stopped before it answered."}
    return {**base, "kind": "reply", "text": answer or "(no answer)"}


class ChatState:
    def __init__(self):
        self.text, self.caret = "", 0
        self.all_selected = False
        self.question: dict | None = None     # the assistant is asking: {id, question, options, secret}
        self.answered_ids: set = set()        # questions answered here (still listed until the hub hears the answer)
        self.pending: dict | None = None      # what was just sent, followed until its answer: see sent()
        self.bubble: dict | None = None       # what the speech bubble says (orb_chat_art.draw_bubble's model)
        self.bubble_open = False
        self.shown_id: int | None = None      # the newest turn whose end was shown (None: not known yet)
        self.told_seq: int | None = None      # the newest say() message shown (None: not known yet)
        self.session: str | None = None
        self.turns: list[dict] = []           # the newest few, as the hub last reported them
        self.seq = 0                          # the hub's newest event, as last reported
        self.busy = False
        self.history: list[str] = []          # what was sent from the bar (up/down bring it back)
        self._hist_i: int | None = None

    @property
    def awaiting(self) -> str | None:
        """What was sent and has not been answered yet (None: nothing)."""
        return self.pending["text"] if self.pending else None

    # ------------------------------------------------------------------ typing
    @property
    def secret(self) -> bool:
        return bool(self.question and self.question.get("secret"))

    def insert(self, s: str) -> None:
        s = s.replace("\r", "").replace("\n", " ").replace("\t", " ")
        if self.all_selected:
            self.text, self.caret, self.all_selected = "", 0, False
        self.text = self.text[:self.caret] + s + self.text[self.caret:]
        self.caret += len(s)

    def char(self, ch: int):
        """A WM_CHAR. -> an action for the window: ("send", text) | ("answer", id, text) | ("close",) | ("paste",) | None."""
        if ch == ENTER:
            text = self.text.strip()
            if not text:
                return None
            self.text, self.caret, self.all_selected = "", 0, False
            self._hist_i = None
            if self.question:
                return ("answer", self.question["id"], text)
            return ("send", text)
        if ch == ESC:
            return ("close",)
        if ch == CTRL_V:
            return ("paste",)
        if ch == CTRL_A:
            self.all_selected = bool(self.text)
            return None
        if ch == BACKSPACE:
            if self.all_selected:
                self.text, self.caret, self.all_selected = "", 0, False
            elif self.caret:
                self.text, self.caret = self.text[:self.caret - 1] + self.text[self.caret:], self.caret - 1
            return None
        if ch == CTRL_BACKSPACE:   # a word
            left = self.text[:self.caret].rstrip()
            cut = len(left) - len(left.split(" ")[-1]) if left else 0
            self.text, self.caret = self.text[:cut] + self.text[self.caret:], cut
            self.all_selected = False
            return None
        if ch >= 32:
            self.insert(chr(ch))
        return None

    def key(self, vk: int, ctrl: bool = False) -> None:
        self.all_selected = False
        if vk in (VK_LEFT, VK_RIGHT) and ctrl:   # a word at a time
            if vk == VK_LEFT:
                left = self.text[:self.caret].rstrip()
                self.caret = len(left) - len(left.split(" ")[-1]) if left else 0
            else:
                rest = self.text[self.caret:]
                skip = len(rest) - len(rest.lstrip())
                self.caret += skip + len(rest[skip:].split(" ")[0])
        elif vk == VK_LEFT:
            self.caret = max(0, self.caret - 1)
        elif vk == VK_RIGHT:
            self.caret = min(len(self.text), self.caret + 1)
        elif vk == VK_HOME:
            self.caret = 0
        elif vk == VK_END:
            self.caret = len(self.text)
        elif vk == VK_DELETE:
            self.text = self.text[:self.caret] + self.text[self.caret + 1:]
        elif vk in (VK_UP, VK_DOWN) and self.history and not self.secret:   # what was sent before
            if self._hist_i is None:
                if vk == VK_DOWN or self.text:
                    return
                self._hist_i = len(self.history)
            self._hist_i += -1 if vk == VK_UP else 1
            if self._hist_i >= len(self.history):
                self._hist_i, self.text = None, ""
            else:
                self._hist_i = max(0, self._hist_i)
                self.text = self.history[self._hist_i]
            self.caret = len(self.text)

    # ------------------------------------------------------------------ the bubble
    def _newest_id(self) -> int:
        return max([t.get("id") or 0 for t in self.turns] + [0])

    def sent(self, text: str) -> None:
        """A message went: the bubble says so at once, and the message is followed until its own answer comes.
        pending: {text, after: the newest turn id then, seq: the newest event then, turn: its turn id once known,
        outcome: what the hub did with it (None until it says), since: when it went}."""
        self.pending = {"text": text, "after": self._newest_id(), "seq": self.seq, "turn": None, "outcome": None,
                        "since": time.time()}
        if not self.history or self.history[-1] != text:
            self.history = (self.history + [text])[-30:]
        self.bubble = {"kind": "waiting", "status": "Sending", "you": text, "since": self.pending["since"]}
        self.bubble_open = True

    def delivered(self, res: dict) -> bool:
        """What the hub did with the message just sent (POST /api/chat's answer, or {"error": ...} when it failed).
        -> True when the bubble changed."""
        p = self.pending
        if not isinstance(res, dict) or p is None:
            return False
        if res.get("error"):
            self.pending = None
            self.bubble = {"kind": "error", "label": "Not sent", "text": str(res["error"]), "you": p["text"]}
            if not self.text:   # what you typed is not lost: it is back in the bar
                self.text, self.caret = p["text"], len(p["text"])
            self.bubble_open = True
            return True
        if isinstance(res.get("turn"), dict):
            p.update(turn=res["turn"].get("id"), outcome="started")
            self.bubble = self._waiting(p)
            return True
        ij = res.get("interjected") or {}
        outcome = ij.get("outcome")
        if ij.get("text"):   # (a /command is taken off the front)
            p["text_sent"] = ij["text"]
        p["outcome"] = outcome
        if outcome == "corrected":   # it joins the turn that is running: that turn's answer is the one
            running = [t for t in self.turns if t.get("status") == "running"]
            p["turn"] = running[-1].get("id") if running else None
        elif outcome == "status":
            self.bubble = {"kind": "note", "label": "Progress", "text": ij.get("answer") or "Working on it.",
                           "you": p["text"], "pending": bool(ij.get("aside"))}
            if not ij.get("aside"):
                self.pending = None
            self.bubble_open = True
            return True
        elif outcome == "stopped":
            self.pending = None
            self.bubble = {"kind": "note", "label": "Stopped", "text": "The running task was stopped.", "you": p["text"]}
            self.bubble_open = True
            return True
        elif outcome in ("refused", "empty"):
            self.pending = None
            why = ij.get("reason") or ("there was nothing to send" if outcome == "empty" else "the hub refused it")
            self.bubble = {"kind": "error", "label": "Not sent", "text": f"It wasn't sent: {why}.", "you": p["text"]}
            self.bubble_open = True
            return True
        self.bubble = self._waiting(p)
        return True

    def _waiting(self, p: dict, turn: dict | None = None) -> dict:
        status = {"queued": "Queued: it runs after the current task", "corrected": "Added to the running task",
                  None: "Sending"}.get(p.get("outcome"), "Working")
        if turn and turn.get("status") == "running" and p.get("outcome") != "corrected":
            status = "Working"
        return {"kind": "waiting", "status": status, "who": _who((turn or {}).get("persona")), "you": p["text"],
                "since": p["since"]}

    def answered(self, qid=None) -> None:
        """An answer to the assistant's question went."""
        if self.question:
            self.answered_ids.add(self.question.get("id"))
        if qid is not None:
            self.answered_ids.add(qid)
        self.question = None
        if self.pending:
            self.bubble = self._waiting(self.pending)
        else:
            self.bubble = {"kind": "waiting", "status": "Carrying on", "you": None, "since": time.time()}

    def _find(self, pred) -> dict | None:
        for t in self.turns:
            if pred(t):
                return t
        return None

    def update(self, state: dict) -> bool:
        """The conversation's state (orb.html, from /api/orb): {session, busy, seq, turns: [{id, message, answer, status,
        persona, seconds}] (the newest few, oldest first), question, said: [{seq, kind, ...}]}. (An older page's
        {last: turn} is taken as turns: [last].) -> True when the bubble should pop out (a new reply or a question),
        even with the bar closed."""
        self.busy = bool(state.get("busy"))
        turns = state.get("turns")
        if turns is None:
            turns = [state["last"]] if state.get("last") else []
        self.turns = [t for t in turns if isinstance(t, dict)]
        session = state.get("session")
        other = session is not None and self.session is not None and session != self.session
        self.seq = int(state.get("seq") or 0) if other else max(self.seq, int(state.get("seq") or 0))
        finished = [t.get("id") or 0 for t in self.turns if t.get("status") in DONE]
        if self.shown_id is None or other:
            # the first look, or another session (new: its turn ids start again; loaded: its turns are old news)
            self.shown_id = max(finished + [0])
            if other:
                if self.pending and self.pending.get("turn") is not None:
                    self.pending = None   # its turn was in the session that is gone
                elif self.pending:        # sent as the session changed: its turn is in the new one, numbered afresh
                    self.pending["after"] = self.shown_id
                if self.bubble and self.bubble.get("kind") in ("waiting", "question") and not self.pending:
                    self.bubble, self.bubble_open = None, False
        if session is not None:
            self.session = session
        q = state.get("question")
        if q and q.get("id") not in self.answered_ids:
            new = not self.question or self.question.get("id") != q.get("id")
            self.question = q
            self.bubble = {"kind": "question", "text": q.get("question", ""), "options": q.get("options") or [],
                           "id": q.get("id")}
            if new:
                self.text, self.caret = "", 0
                self.bubble_open = True
            return new
        if not q:
            self.answered_ids.clear()
        was_question = self.question is not None
        self.question = None
        told = state.get("told") or {}
        running = self._find(lambda t: t.get("status") == "running")
        if self.told_seq is None or other:   # (the first look, or another session: a message from before is not news)
            self.told_seq = told.get("seq") or 0
        elif told.get("text") and (told.get("seq") or 0) > self.told_seq and (running or self.busy):
            # the assistant told you something while it works (say()): it pops out, and stays until the answer comes
            self.told_seq = told["seq"]
            self.bubble = {"kind": "reply", "text": told["text"], "you": self.awaiting or (running or {}).get("message"),
                           "persona": told.get("persona"), "said": True}
            self.bubble_open = True
            return True
        if self.pending:
            return self._follow(state, was_question)
        # nothing of ours outstanding: a turn that ended since (sent from the dashboard, the phone, ...) pops out
        new = [t for t in self.turns if t.get("status") in DONE and (t.get("id") or 0) > (self.shown_id or 0)]
        if new:
            t = new[-1]
            self.bubble = turn_bubble(t)
            self.shown_id = t.get("id") or 0
            self.bubble_open = True
            return True
        if was_question and self.bubble and self.bubble.get("kind") == "question":
            running = self._find(lambda t: t.get("status") == "running")
            self.bubble = {"kind": "waiting", "status": "Working", "who": _who((running or {}).get("persona")),
                           "you": None, "since": time.time()}
        return False

    def _follow(self, state: dict, was_question: bool) -> bool:
        p = self.pending
        if p.get("outcome") == "status":   # the task's own model answers on the side: an "aside" event
            for s in state.get("said") or []:
                if s.get("kind") == "aside" and (s.get("seq") or 0) > p["seq"]:
                    self.pending = None
                    self.bubble = {"kind": "reply", "label": "Progress", "text": s.get("answer") or "", "you": p["text"],
                                   "persona": s.get("persona")}
                    self.bubble_open = True
                    return True
            if not self.busy:   # the task ended first: the quick line already shown is all there is
                self.pending = None
                if self.bubble and self.bubble.get("kind") == "note":
                    self.bubble["pending"] = False
            return False
        if p.get("turn") is None:   # not told yet which turn it is: the first new turn that carries its text
            want = {p["text"].strip(), (p.get("text_sent") or "").strip()} - {""}
            t = self._find(lambda t: (t.get("id") or 0) > p["after"] and (t.get("message") or "").strip() in want)
            if t is None:
                if p.get("outcome") is None and not self.busy and time.time() - p["since"] > 30:
                    self.pending = None   # (the send never reported back and nothing ran: stop saying "Sending")
                    self.bubble = {"kind": "error", "label": "No answer", "text": "The hub never picked this message up.",
                                   "you": p["text"]}
                    self.bubble_open = True
                    return True
                if was_question:
                    self.bubble = self._waiting(p)
                return False
            p["turn"] = t.get("id")
        t = self._find(lambda t: t.get("id") == p["turn"])
        if t is None:
            return False
        if t.get("status") not in DONE:
            if not (self.bubble and self.bubble.get("said")):   # what the assistant said mid-task stays until the answer
                self.bubble = self._waiting(p, t)
            return False
        self.pending = None
        b = turn_bubble(t)
        if p.get("outcome") == "corrected":
            b["you"] = p["text"]
        self.bubble = b
        self.shown_id = max(self.shown_id or 0, t.get("id") or 0)
        self.bubble_open = True
        return True

    def dismiss(self) -> None:
        self.bubble_open = False
