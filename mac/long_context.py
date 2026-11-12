"""How long a prompt the model behind mac/start_strata.sh takes, and what it costs: one fresh prompt per length, each with a
code hidden at a depth (default halfway) that the model is asked for at the end.

    python mac/long_context.py                                   # 16k .. 255k tokens
    python mac/long_context.py --lengths 32000,128000 --depth 0.9

Per length: the server's prompt token count, time to the first answer token (prefill tok/s), decode tok/s, whether the
answer has the code, and while it ran the engine's peak resident memory, the swap used and macOS's lowest free-memory
percentage. Each prompt is new (a random tag first), so nothing cached is reused. Raw results: --out (JSON).
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

WORDS = ("alpha beta gamma delta orbit cache vector ledger quartz signal harbor ember tundra matrix copper falcon "
         "lattice prism meadow cinder violet granite saffron cobalt willow pixel").split()


def filler_block(rng: random.Random, i: int) -> str:
    """A small, varied Python function (so the text doesn't repeat and the model has to look)."""
    a, b = rng.sample(WORDS, 2)
    n, m = rng.randint(2, 999), rng.randint(2, 99)
    return (f"def {a}_{b}_{i}(items, limit={n}):\n"
            f"    \"\"\"Return the {a} {b} of items, at most {n} of them, scaled by {m}.\"\"\"\n"
            f"    out = [x * {m} for x in items if x % {rng.randint(2, 9)} != 0]\n"
            f"    return sorted(out)[:limit]\n\n")


def build(chars: int, depth: float, rng: random.Random) -> tuple[str, str]:
    code = f"{rng.randint(100000, 999999)}"
    project = rng.choice(WORDS) + "-" + rng.choice(WORDS)
    needle = f"# NOTE: the vault code for project {project} is {code}. Remember it.\n\n"
    parts, size, i = [], 0, 0
    while size < chars:
        blk = filler_block(rng, i)
        parts.append(blk)
        size += len(blk)
        i += 1
    parts.insert(int(len(parts) * depth), needle)
    tag = "".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=12))
    prompt = (f"[run {tag}] Below is a long Python file.\n\n" + "".join(parts) +
              f"\nQuestion: what is the vault code for project {project}? Answer with just the code.")
    return prompt, code


class Mem(threading.Thread):
    """Samples the engine's RSS, the swap used and macOS's free-memory percentage every 2 s."""
    def __init__(self):
        super().__init__(daemon=True)
        self.stop = threading.Event()
        self.rss = self.swap = 0.0
        self.free = 100

    def run(self):
        pid = subprocess.run(["pgrep", "-f", "strata_mlx.serve"], capture_output=True, text=True).stdout.split()
        while not self.stop.is_set():
            try:
                if pid:
                    rss = int(subprocess.run(["ps", "-o", "rss=", "-p", pid[0]], capture_output=True, text=True).stdout or 0)
                    self.rss = max(self.rss, rss / 1048576)
                sw = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
                self.swap = max(self.swap, float(sw.split("used = ")[1].split("M")[0]) / 1024)
                mp = subprocess.run(["memory_pressure"], capture_output=True, text=True).stdout
                self.free = min(self.free, int(mp.rsplit("percentage: ", 1)[1].split("%")[0]))
            except (OSError, ValueError, IndexError):
                pass
            self.stop.wait(2)


def ask(url: str, model: str, prompt: str, max_tokens: int, timeout: float) -> dict:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": True, "max_tokens": max_tokens,
            "temperature": 0, "reasoning_effort": "none", "stream_options": {"include_usage": True}}
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    first = last = None
    text, usage = [], {}
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            ev = json.loads(line[5:])
            usage = ev.get("usage") or usage
            for c in ev.get("choices") or []:
                d = c.get("delta") or {}
                piece = d.get("content") or d.get("reasoning_content") or ""
                if piece:
                    now = time.perf_counter()
                    first = first or now
                    last = now
                    text.append(d.get("content") or "")
    if first is None:
        raise RuntimeError("no tokens")
    return {"prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
            "ttft_s": first - t0, "decode_s": last - first, "answer": "".join(text).strip()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8083/v1")
    ap.add_argument("--model", default="qwen3.8-flash-next-coder")
    ap.add_argument("--lengths", default="16000,32000,64000,128000,192000,255000")
    ap.add_argument("--depth", type=float, default=0.5)
    ap.add_argument("--max-tokens", type=int, default=64)
    ap.add_argument("--timeout", type=float, default=7200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="workspace/long_context.json")
    a = ap.parse_args()
    rng = random.Random(a.seed)

    # characters a token: measured once on a short prompt of the same kind
    p, _ = build(20000, a.depth, rng)
    cal = ask(a.url, a.model, p, 1, a.timeout)
    cpt = len(p) / cal["prompt_tokens"]
    print(f"{a.url}  {a.model}  ({cpt:.2f} characters a token)\n", flush=True)

    rows = []
    for n in [int(x) for x in a.lengths.split(",")]:
        prompt, code = build(int(n * cpt * 0.995), a.depth, rng)
        mem = Mem()
        mem.start()
        try:
            r = ask(a.url, a.model, prompt, a.max_tokens, a.timeout)
            err = None
        except Exception as e:   # (a refusal past the window, a timeout) is a result too
            r, err = {}, f"{type(e).__name__}: {e}"
        mem.stop.set()
        mem.join()
        row = {"target": n, **r, "error": err, "engine_rss_gb": round(mem.rss, 1), "swap_gb": round(mem.swap, 2),
               "min_free_pct": mem.free}
        if r:
            row["recalled"] = code in r["answer"]
            row["prefill_tps"] = (r["prompt_tokens"] or n) / r["ttft_s"]
            ct = r["completion_tokens"] or 1
            row["decode_tps"] = (ct - 1) / r["decode_s"] if r["decode_s"] > 0 else None
            print(f"  {r['prompt_tokens']:>7} tokens: first token {r['ttft_s']:7.1f} s ({row['prefill_tps']:5.0f} tok/s), "
                  f"decode {row['decode_tps'] or 0:5.1f} tok/s, recalled {'yes' if row['recalled'] else 'NO'} "
                  f"({r['answer'][:30]!r}), engine {mem.rss:.1f} GB, swap {mem.swap:.2f} GB, free >= {mem.free}%",
                  flush=True)
        else:
            print(f"  ~{n:>6} tokens: FAILED {err}  (engine {mem.rss:.1f} GB, swap {mem.swap:.2f} GB)", flush=True)
        rows.append(row)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps({"url": a.url, "model": a.model, "depth": a.depth, "rows": rows}, indent=1))

    print("\n| prompt tokens | first token | prefill tok/s | decode tok/s | recalled | engine RSS | swap | free min |")
    print("| ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: |")
    for w in rows:
        if w.get("error"):
            print(f"| ~{w['target']} | failed: {w['error'][:60]} | | | | {w['engine_rss_gb']} GB | {w['swap_gb']} GB | {w['min_free_pct']}% |")
        else:
            print(f"| {w['prompt_tokens']} | {w['ttft_s']:.1f} s | {w['prefill_tps']:.0f} | {w['decode_tps'] or 0:.1f} | "
                  f"{'yes' if w['recalled'] else 'no'} | {w['engine_rss_gb']} GB | {w['swap_gb']} GB | {w['min_free_pct']}% |")
    print(f"\nraw: {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
