"""enhance: before the worker starts, the task's own model looks at the user's message and either leaves it
alone or improves it (config `enhance.enabled`, off by default; the dashboard's composer chip, `paragon --enhance`,
`/enhance on|off`). Idea adapted from github.com/severity1/claude-code-prompt-improver: it does not rewrite clear
prompts, and it asks the user 1-6 questions when a prompt is genuinely vague. Its three rules carried over:
trust the user's intent by default, read the conversation before anything else, never block the turn.

    <message>            when the toggle is on, this message gets one look from the model the turn will run on.
                       The reply is one line of JSON: pass (leave it alone), rewrite (an improved request) or
                       ask (a few questions, asked the way ask_user asks, then the answers join the request).
    *<message>           this one message skips the enhancer (the `*` is dropped before the worker sees it).
    /command, resume     also skipped: the command says what to do, and a resumed task has its own conversation.

What the worker works to is the enhanced text. Everything else keeps the user's own words: routing, skills, tools,
memory, history and the final() gate all judge the message as it was typed, and the enhanced text is stored beside it
on the task (Task.enhanced), so a wrong rewrite shows up as a wrong answer with the user's words next to it, not as
a change to what they asked. A pass, an error, an unusable reply or a Stop: the turn carries on with the user's words.

The model is told (enhance.SYSTEM):

  - keep every requirement, name, number, path and constraint the user gave, word for word where it matters;
  - add only what follows from the conversation or the memory notes it is shown, and say where an addition came from;
  - never invent a fact, file, number, name or preference;
  - make the deliverable and how someone would check it explicit, when the message makes that knowable;
  - keep it short: it is a request, not a plan.

`ask` only when a wrong guess would waste the whole task (a deliverable that could be two different things, a rule
with two readings the user would care about): 1-3 questions, each with options, asked one at a time in the chat the
way ask_user asks them. The answers are joined to the request as the user's own words; the enhancer is not asked again.

Cost (why it runs before the worker's first request, never in the middle of its conversation): one extra model call
per turn when on. On a server with one slot (Strata) any side call replaces the worker's prompt, so its next step
reads all of it again - 0 of 18,518 tokens reused, 55 s and a RAM dip at 124k, live (jevh/light.py's docstring). Run
before the worker starts, that costs nothing the worker would have kept anyway; in the middle it would cost the whole
conversation so far. Thinking is off for this call and temperature is 0, the way jevh/light.py asks a side question.

Settings (config.yaml `enhance:`; workspace/settings.yaml lays over it, so the chip persists - jevh/settings.py):

    enhance:
      enabled: false   # the toggle (the dashboard's chip, `paragon --enhance`, `/enhance on|off`)
      max_tokens: 700  # one short line of JSON: a thinking model spends part of it thinking
"""
from __future__ import annotations

import inspect
import json
import re
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

from .light import _no_thinking

DEFAULTS = {"enabled": False, "max_tokens": 700}
ACTIONS = ("pass", "rewrite", "ask")
MAX_QUESTIONS = 3            # ("ask" is 1-3 questions; the repo this came from asks up to 6)
MAX_TEXT = 4000              # an enhanced request longer than this is not an enhancement
NUM = re.compile(r"\d+(?:[.,]\d+)?")


def settings(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULTS, **((raw or {}).get("enhance") or {})}


def skip_prefix(message: str) -> tuple[bool, str]:
    """`*` before a message: the enhancer stands down for it. -> (skipped, the message without the star)."""
    text = str(message or "")
    lead = text[:len(text) - len(text.lstrip())]
    body = text.lstrip()
    if body.startswith("*"):
        return True, lead + body[1:].lstrip()
    return False, text


def stands_down(message: str) -> str:
    """Why the enhancer takes no look at this message ("" = it looks). Commands and near-empty messages only: a
    conversation's short replies are the model's call, not a rule's - it is shown the turns above them."""
    text = (message or "").strip()
    if not text:
        return "empty"
    if text.startswith("/"):
        return "a command"
    return ""


SYSTEM = """You read one message a person is about to send to their assistant, and decide what to do with it. You are
not the assistant: you do no work, you answer one line of JSON and nothing else.

{"action": "pass" | "rewrite" | "ask", "text": "...", "why": "...", "questions": [{"q": "...", "options": ["...", "..."]}]}

pass  - leave the message exactly as it is. This is right most of the time: the message is clear enough to act on,
          or it is a short reply in a conversation ("yes please", "hello", "continue", "not now").
rewrite - write what they mean, once. Only when the message leaves something the assistant would otherwise guess at,
          and the turns below say what it is.
ask   - only when a wrong guess would waste the whole task: the thing to produce could be two different things, or a
          rule the user would care about has two readings and nothing above settles it. 1 to 3 questions, each with
          2 to 6 short options; "text" is what you would send if they answered nothing.

How to rewrite (every one of these holds, or pass instead):
- Keep every requirement, name, number, path and constraint they wrote, word for word where it matters.
- Add only what follows from the turns or the notes below, and say where it came from, in brackets.
- Never invent a fact, file, number, name or preference, and never guess at something the turns do not settle.
- Make clear what the finished thing is and how someone would check it, when the message makes that knowable.
- Keep it short: a few sentences, no plan, no steps, no politeness. Do not restate what they already said.

Reasoning is not wanted; one line of JSON is."""


def prompt(message: str, recent_conversation: str = "", memory_snippets: Iterable[str] = (),
           persona: Any = None) -> str:
    """The one question the model is asked: the message, the turns above it, the notes that share words with it."""
    who = ""
    if persona is not None:
        name = getattr(persona, "name", "") or str(persona)
        who = f"{name}" + (f" - {persona.description}" if getattr(persona, "description", "") else "")
    turns = (recent_conversation or "").strip() or "(none: this is the first message of the session)"
    notes = [str(n).strip() for n in memory_snippets or () if str(n).strip()]
    mem = "\n\n".join(notes[:4]).strip() or "(none)"
    return (f"{SYSTEM}\n\n---\n\nThe assistant that does this kind of work: {who or '(not picked yet)'}\n\n"
            f"Conversation so far, oldest first:\n{turns}\n\nNotes from memory that share words with the message:"
            f"\n{mem}\n\nThe message:\n\n{message}")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in NUM.findall(text or "")}


def usable(original: str, text: str) -> tuple[bool, str]:
    """A rewrite that dropped a number the user wrote or ran past the limit is not an enhancement: pass instead."""
    t = str(text or "").strip()
    if not t or t == (original or "").strip():
        return False, "the rewrite is the message itself"
    if len(t) > MAX_TEXT:
        return False, "the rewrite is longer than an enhancement should be"
    # a number the user is swapping out ("with 31 instead of 17") is meant to go: live, "do that again but with 31
    # instead of 17" -> "What is 31 times 23?" (3/3) was a good rewrite that this check threw away
    lost = _numbers(original) - _numbers(t) - _replaced(original)
    if lost:
        return False, f"the rewrite dropped {', '.join(sorted(lost))}"
    # live (Strata, 3/3): "summarise the 3 PDFs in C:/reports into one page" came back as "...located in... a single
    # one-page document" - a paraphrase that adds nothing the worker needs, only an "Enhanced prompt" box to read.
    # A number the message did not have came from the conversation (a resolved "that"): that is not a paraphrase.
    if len(_words(t) - _words(original)) <= PARAPHRASE_WORDS and not _numbers(t) - _numbers(original):
        return False, "the rewrite only rephrases the message"
    return True, ""


PARAPHRASE_WORDS = 3   # a rewrite adding this many new words or fewer is a paraphrase: pass


def _replaced(text: str) -> set[str]:
    """Numbers the user is replacing: "31 instead of 17", "use 5 rather than 3", "not 10 but 12" (17, 3 and 10)."""
    found = re.findall(r"\b(?:instead\s+of|rather\s+than|in\s+place\s+of|not)\s+(" + NUM.pattern + r")",
                       (text or "").lower())
    return {n.replace(",", ".") for n in found}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", (text or "").lower()))


def parse_reply(reply: str) -> dict[str, Any]:
    """The model's reply as {action, text, questions, why} - or pass, whatever it is (a bad reply never blocks
    the turn)."""
    raw = re.sub(r"<think>.*?</think>", "", reply or "", flags=re.S)
    m = re.search(r"\{.*\}", raw, flags=re.S)
    got = None
    if m:
        try:
            got = json.loads(m.group(0))
        except (ValueError, TypeError):
            got = None
    if not isinstance(got, dict):
        return {"action": "pass", "text": "", "questions": [], "why": "not JSON: passed"}
    action = str(got.get("action") or "pass").strip().lower()
    if action not in ACTIONS:
        return {"action": "pass", "text": "", "questions": [], "why": f"unknown action {action!r}"}
    why = " ".join(str(got.get("why") or "").split())[:300]
    text = str(got.get("text") or "").strip()
    questions = []
    for q in (got.get("questions") or [])[:MAX_QUESTIONS]:
        if isinstance(q, str):
            q = {"q": q}
        if not isinstance(q, dict):
            continue
        label = " ".join(str(q.get("q") or "").split())
        if not label:
            continue
        opts = [str(o).strip() for o in (q.get("options") or [])][:6]
        questions.append({"q": label, "options": [o for o in opts if o]})
    if action == "ask" and not questions:
        return {"action": "pass", "text": text, "questions": [], "why": "ask with no questions"}
    return {"action": action, "text": text, "questions": questions, "why": why}


def enhance(llm, message: str, recent_conversation: str = "", memory_snippets: Iterable[str] = (),
            persona: Any = None, s: dict[str, Any] | None = None,
            cancel: Any = None) -> dict[str, Any]:
    """One look at `message` by `llm`, the model the turn's worker runs on. -> {action: pass|rewrite|ask, text,
    questions, why, model, seconds}. The harness treats any failure as a pass: a broken enhancer must never stop a
    turn."""
    s = s or settings(None)
    started = time.perf_counter()
    model = str(getattr(llm, "model", "") or getattr(llm, "name", "") or "?")
    try:
        kwargs: dict[str, Any] = {}
        try:
            params = inspect.signature(llm.chat).parameters
        except (TypeError, ValueError):
            params = {}
        takes_any = any(p.kind == p.VAR_KEYWORD for p in params.values())
        if "body_extra" in params or takes_any:   # (a quick side question: small budget, no thinking, temperature 0)
            kwargs["body_extra"] = {"max_tokens": int(s["max_tokens"]), "temperature": 0,
                                    **_no_thinking(llm), **(s.get("extra") or {})}
        if ("cancel" in params or takes_any) and cancel is not None:
            kwargs["cancel"] = cancel
        out = llm.chat([{"role": "user", "content": prompt(message, recent_conversation, memory_snippets,
                                                  persona)}], **kwargs)
    except Exception as e:   # noqa: BLE001 - the enhancer never decides the turn: the user's own words do
        return {"action": "pass", "text": "", "questions": [], "why": f"{type(e).__name__}: {e}"[:200],
                "model": model, "seconds": round(time.perf_counter() - started, 2)}
    got = parse_reply(getattr(out, "text", "") or "")
    got["model"], got["seconds"] = model, round(time.perf_counter() - started, 2)
    if got["action"] == "rewrite":
        ok, why = usable(message, got["text"])
        if not ok:
            return {"action": "pass", "text": "", "questions": [], "why": why, "model": model,
                    "seconds": got["seconds"]}
    return got


def joined(message: str, answers: Sequence[tuple[str, str]], text: str = "") -> str:
    """The request after the enhancer's questions were asked: the user's message, then their answers, as their words."""
    body = (text or message).strip()
    lines = [f"- {q}\n  {a.strip()}" for q, a in answers if (a or "").strip()]
    return "\n\n".join([body, "What the user answered when asked:\n" + "\n".join(lines)]
                        if lines else [body])
