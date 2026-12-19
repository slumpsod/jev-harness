"""Live speed probe: replays a real harness session against an OpenAI-style server and times it from the client side.

Engine-agnostic (llama.cpp, Strata, anything with /v1/chat/completions + streaming), so engines are compared on the
same footing: what the harness itself would wait for.

Per repeat it sends the session the way a worker grows it:
  cold      the first part of the session (--cold-chars of it), nothing cached: prompt reading + writing
  step i    the same prefix plus the next messages (a tool result, a reply): the start is reused, only the new
            part is read, as on every harness step
Reported per call: time to first token (TTFT: prompt reading), writing speed (tokens after the first / time),
and the tokens the server counted. The session is flattened to plain user/assistant text so any template takes it.

    python evals/bench/deepseek_probe.py --url http://127.0.0.1:8085/v1 --model x --label llamacpp-b12521
    python evals/bench/deepseek_probe.py --report            # every saved probe run, side by side

Results append to deepseek_probe_raw.json through evals/_out.py (workspace/evals/<backend>/bench/ by default).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _out  # noqa: E402

RAW = HERE / "deepseek_probe_raw.json"
ROOT = HERE.parent.parent
SESSIONS = ROOT / "workspace" / "sessions"


def _text(m: dict) -> str:
    c = m.get("content")
    if isinstance(c, list):
        c = "\n".join(p.get("text", "") for p in c if isinstance(p, dict))
    c = c or ""
    for tc in m.get("tool_calls") or []:
        f = tc.get("function") or {}
        c += f"\n[tool call {f.get('name')}] {f.get('arguments', '')}"
    return c


def flatten(messages: list[dict]) -> list[dict]:
    """Plain alternating user/assistant turns (tool results become user turns), merged where roles repeat."""
    out: list[dict] = []
    for m in messages:
        role = "assistant" if m.get("role") == "assistant" else "user"
        t = _text(m)
        if m.get("role") == "tool":
            t = "[tool result]\n" + t
        if not t.strip():
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + t
        else:
            out.append({"role": role, "content": t})
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "(continue)"})
    return out


def pick_session(path: str | None) -> tuple[str, list[dict]]:
    if path:
        p = Path(path)
    else:
        cands = sorted(SESSIONS.glob("*/*/checkpoint.json"), key=lambda q: q.stat().st_mtime, reverse=True)
        p = next(q for q in cands if sum(len(_text(m)) for m in json.loads(q.read_text("utf-8")).get("messages", [])) > 60000)
    d = json.loads(p.read_text("utf-8"))
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p), flatten(d.get("messages", []))


def stream(url: str, model: str, messages: list[dict], max_tokens: int, extra: dict, timeout: float) -> dict:
    t0 = time.perf_counter()
    try:
        return _stream(url, model, messages, max_tokens, extra, timeout)
    except OSError as e:   # the server died mid-reply (an engine crash is a result, not the end of the run)
        return {"error": f"{type(e).__name__}: {e}"[:300], "total_s": round(time.perf_counter() - t0, 2), "ttft_s": None,
                "prompt_tokens": None, "out_tokens": 0, "decode_tps": None}


def _stream(url: str, model: str, messages: list[dict], max_tokens: int, extra: dict, timeout: float) -> dict:
    body = {"model": model, "messages": messages, "stream": True, "max_tokens": max_tokens,
            "stream_options": {"include_usage": True}, "temperature": 1.0, "top_p": 1.0, **extra}
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    first = last = None
    pieces = 0
    usage: dict = {}
    timings: dict = {}
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                ev = json.loads(data)
            except ValueError:
                continue
            if ev.get("error"):
                err = ev["error"].get("message") if isinstance(ev["error"], dict) else str(ev["error"])
                return {"error": str(err)[:300], "total_s": round(time.perf_counter() - t0, 2), "ttft_s": None,
                        "prompt_tokens": None, "out_tokens": pieces, "decode_tps": None}
            usage = ev.get("usage") or usage
            timings = ev.get("timings") or timings
            for ch in ev.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content") or d.get("reasoning_content") or d.get("reasoning"):
                    now = time.perf_counter()
                    first = first or now
                    last = now
                    pieces += 1
    t1 = time.perf_counter()
    out_tok = usage.get("completion_tokens") or pieces
    gen_s = (last - first) if (first and last and last > first) else None
    return {"ttft_s": round((first or t1) - t0, 2), "total_s": round(t1 - t0, 2), "prompt_tokens": usage.get("prompt_tokens"),
            "out_tokens": out_tok, "decode_tps": round((out_tok - 1) / gen_s, 2) if gen_s and out_tok > 1 else None,
            "server_prompt_n": timings.get("prompt_n"), "server_prompt_tps": timings.get("prompt_per_second"),
            "server_decode_tps": timings.get("predicted_per_second"), "draft_n": timings.get("draft_n"),
            "draft_accepted": timings.get("draft_n_accepted")}


def run(a) -> dict:
    src, conv = pick_session(a.session)
    cold, size = 0, 0
    while cold < len(conv) and size < a.cold_chars:
        size += len(conv[cold]["content"])
        cold += 1
    if conv[cold - 1]["role"] != "user":
        cold += 1
    extra = json.loads(a.extra) if a.extra else {}
    rows = []
    for rep in range(a.reps):
        # a different cold prefix per repeat (a nonce up front) so no engine serves a repeat from its prompt cache
        nonce = {"role": "user", "content": f"[probe run {time.time():.0f}-{rep}]"}
        cur = cold
        msgs = [dict(conv[0], content=nonce["content"] + "\n" + conv[0]["content"])] + conv[1:cur]
        r = stream(a.url, a.model, msgs, a.max_tokens, extra, a.timeout)
        rows.append({"rep": rep, "kind": "cold", "msgs": len(msgs), **r})
        print(f"rep {rep} cold   prompt {r['prompt_tokens']}  ttft {r['ttft_s']}s  decode {r['decode_tps']} tok/s"
              + (f"  ERROR {r['error']}" if r.get("error") else ""), flush=True)
        if r.get("error"):
            continue
        for step in range(a.steps):
            nxt = cur + 2
            if nxt > len(conv):
                break
            if conv[nxt - 1]["role"] != "user":
                nxt += 1
            msgs = [msgs[0]] + conv[1:nxt]
            cur = nxt
            r = stream(a.url, a.model, msgs, a.max_tokens, extra, a.timeout)
            rows.append({"rep": rep, "kind": "step", "step": step, "msgs": len(msgs), **r})
            print(f"rep {rep} step {step} prompt {r['prompt_tokens']}  ttft {r['ttft_s']}s  decode {r['decode_tps']} tok/s"
                  + (f"  ERROR {r['error']}" if r.get("error") else ""), flush=True)
            if r.get("error"):
                break
    return {"label": a.label, "url": a.url, "model": a.model, "session": src, "cold_chars": a.cold_chars,
            "max_tokens": a.max_tokens, "extra": extra, "when": time.strftime("%Y-%m-%d %H:%M"), "note": a.note, "rows": rows}


def summarize(run_: dict) -> str:
    rows = run_["rows"]

    def med(kind, key):
        v = [r[key] for r in rows if r["kind"] == kind and r.get(key) is not None]
        return round(statistics.median(v), 2) if v else None
    cold_p = med("cold", "prompt_tokens")
    return (f"{run_['label']:<34} cold: {cold_p} tok, ttft {med('cold', 'ttft_s')} s, decode {med('cold', 'decode_tps')} | "
            f"steps: ttft {med('step', 'ttft_s')} s, decode {med('step', 'decode_tps')} tok/s "
            f"(n={sum(1 for r in rows if r['kind'] == 'step')}, errors {sum(1 for r in rows if r.get('error'))}, {run_['when']})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8085/v1")
    ap.add_argument("--model", default="deepseek")
    ap.add_argument("--label", default="")
    ap.add_argument("--note", default="", help="free text saved with the run (engine flags, RAM free, ...)")
    ap.add_argument("--session", help="a checkpoint.json (default: the newest one with 60k+ characters)")
    ap.add_argument("--cold-chars", type=int, default=60000, help="characters of the session in the cold prompt")
    ap.add_argument("--steps", type=int, default=3)
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--max-tokens", type=int, default=300)
    ap.add_argument("--extra", help='JSON laid over each request body, e.g. {"chat_template_kwargs":{"enable_thinking":false}}')
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--report", action="store_true", help="summaries of this machine's saved runs, nothing sent")
    ap.add_argument("--offline", action="store_true", help="summaries of the committed runs (or --out's), nothing sent")
    _out.add_args(ap)
    a = ap.parse_args()
    out = _out.Out.of(a)
    src = out.read(RAW) if a.offline else out.write(RAW)
    saved = json.loads(src.read_text("utf-8")) if src.exists() else []
    if a.report or a.offline:
        for r in saved:
            print(summarize(r))
        return
    res = run(a)
    saved.append(res)
    dst = out.write(RAW)
    dst.write_text(json.dumps(saved, indent=1), "utf-8")
    print(summarize(res))
    print("saved:", out.where(dst))


if __name__ == "__main__":
    main()
