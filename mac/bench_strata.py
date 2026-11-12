"""Decode and prefill speeds of the model behind an OpenAI-compatible server (mac/start_strata.sh), through its API.

    python mac/bench_strata.py                                   # http://127.0.0.1:8083/v1, 3 repeats
    python mac/bench_strata.py --url http://127.0.0.1:1234/v1 --model qwen3.8-27b   # LM Studio, to compare

For each prompt length it sends a fresh prompt (a random tag at the start, so no cached conversation is reused) and
streams the answer:
  prefill tok/s = prompt tokens / time to the first answer token (the server's usage count when it gives one)
  decode tok/s  = answer tokens after the first / time from the first token to the last
Thinking is turned off (reasoning_effort: none) and the temperature is 0 so the answers have the same length from run
to run. Plain stdlib; prints a table and writes the raw runs to --out (default workspace/bench_strata.json).
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import string
import sys
import time
import urllib.request
from pathlib import Path

FILLER = ("def merge_intervals(intervals):\n    intervals.sort(key=lambda x: x[0])\n    out = []\n"
          "    for s, e in intervals:\n        if out and s <= out[-1][1]:\n            out[-1][1] = max(out[-1][1], e)\n"
          "        else:\n            out.append([s, e])\n    return out\n\n")
ASK = "\nReview the code above. Then write a Python function that parses an ISO-8601 duration, with tests."


def prompt_of(tokens: int) -> str:
    tag = "".join(random.choices(string.ascii_lowercase, k=12))
    body = FILLER * max(0, (tokens - 40) // 75)          # ~75 tokens a copy for Qwen's tokenizer
    return f"[run {tag}]\n{body}{ASK}"


def one(url: str, model: str, prompt: str, max_tokens: int, timeout: float) -> dict:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": True,
            "max_tokens": max_tokens, "temperature": 0, "reasoning_effort": "none",
            "stream_options": {"include_usage": True}}
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    first = last = None
    chunks = 0
    usage = {}
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            ev = json.loads(data)
            if ev.get("usage"):
                usage = ev["usage"]
            for c in ev.get("choices") or []:
                d = c.get("delta") or {}
                if d.get("content") or d.get("reasoning_content") or d.get("reasoning"):
                    now = time.perf_counter()
                    first = first or now
                    last = now
                    chunks += 1
    if first is None:
        raise RuntimeError("the server sent no tokens")
    out_tokens = usage.get("completion_tokens") or chunks
    return {"prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": out_tokens, "ttft_s": first - t0,
            "decode_s": last - first, "usage_from_server": bool(usage)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8083/v1")
    ap.add_argument("--model", default="qwen3.8-flash-next-coder")
    ap.add_argument("--lengths", default="128,1200,8000", help="prompt lengths in tokens, about")
    ap.add_argument("--max-tokens", type=int, default=256)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--out", default="workspace/bench_strata.json")
    a = ap.parse_args()

    print(f"{a.url}  model {a.model}  {a.reps} repeats, {a.max_tokens} answer tokens\n")
    print("warming up ...", flush=True)
    one(a.url, a.model, prompt_of(64), 16, a.timeout)
    runs = []
    for n in [int(x) for x in a.lengths.split(",")]:
        for i in range(a.reps):
            r = one(a.url, a.model, prompt_of(n), a.max_tokens, a.timeout)
            r["target"] = n
            p = r["prompt_tokens"] or n
            r["prefill_tps"] = p / r["ttft_s"]
            r["decode_tps"] = (r["completion_tokens"] - 1) / r["decode_s"] if r["decode_s"] > 0 else float("nan")
            runs.append(r)
            print(f"  ~{n:>6} prompt tokens, run {i + 1}: prefill {r['prefill_tps']:7.1f} tok/s "
                  f"(first token {r['ttft_s']:.2f} s), decode {r['decode_tps']:6.1f} tok/s "
                  f"({r['completion_tokens']} tokens)", flush=True)
    print("\n| prompt tokens | prefill tok/s | first token (s) | decode tok/s |")
    print("| ---: | ---: | ---: | ---: |")
    for n in sorted({r["target"] for r in runs}):
        rs = [r for r in runs if r["target"] == n]
        pt = rs[0]["prompt_tokens"] or f"~{n}"
        rng = lambda k, f: f"{f.format(min(r[k] for r in rs))}-{f.format(max(r[k] for r in rs))}"
        print(f"| {pt} | {rng('prefill_tps', '{:.0f}')} | {rng('ttft_s', '{:.2f}')} | {rng('decode_tps', '{:.1f}')} |")
    if not all(r["usage_from_server"] for r in runs):
        print("\n(the server gave no token counts: prompt sizes are estimates and answer tokens are stream chunks)")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"url": a.url, "model": a.model, "time": time.strftime("%Y-%m-%d %H:%M"),
                                       "runs": runs}, indent=1))
    print(f"\nraw runs: {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
