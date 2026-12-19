# Qwen4-35B-A3B: the main model (since 2026-12-04)

**Status: Jed's main model (`models.strong`) since 2026-12-04**, Q8_0 on the 3090 through `providers.qwen4` (:8086),
400k context, no MTP, `--moe-cache-cpu-share 0.95`, ~47-48 tok/s in the harness; the strong-model keeper keeps it up.
The sections below are in the order they were written: the plan before it was loaded (2026-12-03), then the
measurements (2026-12-04). "Still to do" is the pre-load list; what is still open is at the end of the last section.

## What it is

`Qwen/Qwen4-35B-A3B` - published 2026-12-03 02:45 UTC, 737 likes, Apache-2.0. HF reports 56.8B BF16 parameters
(113.7 GB), which is 35B of model + a 20.5B per-layer n-gram table + a 2B MTP head.

| | |
|---|---|
| Architecture | `qwen4_moe` in transformers, GGUF arch `qwen4exp`. 40 layers: 3 Gated DeltaNet linear-attention layers then 1 Qwen Sparse Attention (QSA) layer, repeated 10x. 256 routed experts, 8 active + 1 shared, expert dim 512, hidden 2048, 4-branch hyper-connections (low-rank 256). |
| Engram | `per_layer_token_embd.weight` = "128 x 160,003,584 = 20.5B values" at layer 2 (Unsloth's engram README). ngram_size 3, 8 heads per ngram, 10,000,000 ngram vocab. |
| Context | 1,048,576 native (config `max_position_embeddings`); 262,144 output cap recommended by Qwen for reasoning. |
| Vision | image + video input (`image-text-to-text`), BF16 mmproj 903 MB. |
| MTP | 1 hidden layer, `mtp-Qwen4-35B-A3B-{BF16,Q8_0,Q4_K_M}.gguf` sidecars, 3.76 / 2.02 / 1.29 GB. |
| Published quality | ggml-org KL vs BF16 (20 x 512 tokens): "Q8_0 0.0359 (94.0% same top token), Q6_K 0.0479 (92.9%), Q4_K_M 0.1252 (87.9%)". Unsloth docs: "scores 61.8 on DeepSWE v1.1 and 21.2 on Terminal-Bench 4.1". |
| Sampling | thinking: temp 1.0, top_p 0.95, top_k 20; non-thinking: temp 0.7, top_p 0.80, top_k 20, presence_penalty 1.5. `reasoning_effort`: off/low/high(default)/xhigh. |

## The GGUFs on disk (official ggml-org repo)

| Quant | File | Resident RAM (their card) |
|---|---|---|
| **Q8_0** (what is wired) | 59.40 GB | **37.6 GB** |
| Q6_K | 51.0 GB | 29.2 GB |
| Q4_K_M (imatrix) | 36.0 GB | 21.9 GB |

"Under llama.cpp's default `--lazy-mode auto`, the per-layer n-gram embedding table (`per_layer_token_embd.weight`,
14.1 GB in `Q4_K_M` and 21.8 GB in `Q6_K`/`Q8_0`) stays on disk and is read on demand rather than loaded into RAM"
(ggml-org card). So Q8_0 is 37.6 GB RAM + 21.8 GB NVMe. Unsloth's UD-Q8_K_XL is 62.3 GB / "41 GB (62 GB)" per their
requirements table, and keeps its table as a separate shard that can be swapped (their `engram/set_split.py`).
Q8_0, mmproj BF16 and mtp Q8_0 are downloading into `llama-bin\models` with the same ranged downloader as the
DeepSeek set: `llama-bin\download-qwen4.ps1` (resumable `.chunks`).

## Why llama.cpp, and which build

- llama.cpp gained this checkpoint **the day it was released**: PR ggml-org/llama.cpp#33626 "model: qwen4",
  merged 2026-12-03T18:18:57Z (merge commit 74e7f44...); it registers `Qwen4MoeForConditionalGeneration` onto the
  existing `qwen4exp` model. First release that contains it: **b12969** (19:27 UTC); newest is **b12973** (23:47 UTC).
- `llama-bin\b11451` (what `start-qwen.ps1` uses), `b12521` and the tandem.cpp fork (its `BASE_COMMIT` f5222f25c is
  llama.cpp at 2026-10-28, and its qwen4exp.cpp has no hyper-connection / `embedding_length_per_layer_input` keys)
  cannot run this file. So the build installed for it: `llama-bin\b12973\bin` (CUDA 13.5 zips, matching this PC's
  driver: `nvidia-smi` prints CUDA UMD 13.5). The release build ships CUDA arch `86-real`
  (ggml/src/ggml-cuda/CMakeLists.txt default set), so the RTX 3090 runs natively - no compiling.
- **Strata cannot run it today**: its arch guard maps `qwen4exp` to Qwen3.8-Flash-Next only
  (`engine/include/strata/artifact/model_family.hpp`), and Flash-Next's geometry is hidden 2560 / 48 layers /
  512 experts / 10 active / ngram vocab 20M - this model is 2048 / 40 / 256 / 8 / 10M. Strata 0.2.25 (2026-12-03)
  added Ling-3.2-Air, not Qwen4.

## Placement on this PC (3090 + RAM only, the 4080 untouched)

Measured 2026-12-03: GPU 0 RTX 4080 16.4 GB (12.5 used), GPU 1 **RTX 3090 24.6 GB (23.0 used, 1.3 free)**, RAM
2 x 32 GB at 6400 (64 GB; 22.7 GB free with the current models loaded).

`-ngl 999 -cmoe --moe-cache-mib 12288`: everything except the 32B of routed experts goes to the 3090 (about 3 GB
at Q8 + mmproj 0.9 + the 2 GB draft head), the experts live in RAM, and llama.cpp's MoE cache keeps the most-used
experts in VRAM for decode. From `llama.cpp/docs/moe-cache.md`: "When the experts of MoE layers stay in host memory
(`-cmoe`, `-ncmoe`, `-ot`), the MoE cache keeps the most used ones in device memory for small batches (decode,
speculative decoding). Large batches still upload the experts they use." `--moe-cache-cpu-share F` trades CPU
computing of cache misses for VRAM upload; `scripts/moe-cache-tune.py` measures the best size/share for the machine
(run it with `-- max-mib` etc. before guessing). `-lm mlock` pins the host experts (the doc: host experts are pinned
with `-lm none|mlock|dio`, "not when they are mmap'd (the default)"); `--lazy-mode on` keeps the engram table off
RAM. Speculative decoding comes from the card: `--spec-type draft-mtp --spec-draft-n-max 3`.
KV (q8_0 kept at every size, `-ctk q8_0 -ctv q8_0 -ctkd q8_0 -ctvd q8_0`): 10 full-attention layers x 2 KV heads x
256 head-dim x K and V = 10,240 values/token, so at the wired 262144 (256k) it is 2.66 GB for the main model + 0.27 GB
for the MTP drafter's 1 layer (1,024 values/token); 128k would be 1.33 + 0.13, the full 1,048,576 window 10.62 + 1.06
GiB. The Gated DeltaNet state is per-slot, not per-token, so it does not grow with context. On the 3090 (24575 MiB)
the fixed load is ~18.2 GiB (--moe-cache-mib 12288 = 12.0 GiB + ~3.3 GiB non-expert weights + 0.9 GiB mmproj + 2.0 GiB
draft head), so 256k lands at ~21.1 GiB with ~2.9 GiB spare; 1M would need --moe-cache-mib ~6144.

Needs: the 3090 free (stop-qwen.ps1 / `strata launch --stop` / `lms unload --all`) and ~45 GB of the 64 GB RAM free.

Budget if it is asked to hold the whole window: `--moe-cache-mib 6144` and, only if needed,
`--moe-cache-cpu-share` up from 0.95 rather than touching the KV quant (q8_0 stays at every context size).
`scripts/moe-cache-tune.py` in llama.cpp measures the right cache size for a machine; run it before guessing.

## How it is wired

- `providers.qwen4` in `config.local.yaml`: port 8086, `model: qwen4-35b-a3b`, `context_length: 262144` (256k), an `engine:`
  block (so Settings offers `qwen4:qwen4-35b-a3b` and the harness starts/stops it: `python -m jevh engine
  start|stop qwen4`), `env: {CUDA_VISIBLE_DEVICES: GPU-be1b88ac-...}` (the 3090 by UUID), `swaps_with:
  [strata, deepseek, deepseek-256k, llamacpp]`, `ready_timeout: 2700`.
- Standalone: `llama-bin\start-qwen4.ps1` (refuses if the 3090 is busy or RAM is short) / `stop-qwen4.ps1`.
- In the Settings dropdown (verified by calling `jevh.settings.model_options()` on the live config):
  `{value: "qwen4:qwen4-35b-a3b", label: "qwen4-35b-a3b", group: "qwen4", loaded: false, starts: true}` -
  the same shape as `deepseek:deepseek-v4.1-flash-coder` and `sensenova:sensenova-loop-9b`. Choosing it writes
  `models.strong: {provider: qwen4, model: qwen4-35b-a3b}` and `jevh.settings.start_chosen()` starts it on Save
  (stopping the providers in `swaps_with`), exactly like the DeepSeek and Strata entries.
- `start-qwen4.ps1` defaults to `-Ctx 262144`, and `stop-qwen4.ps1` kills only the pid in `logs\qwen4-server.pid`.
- `start-qwen4.ps1` also refuses to start while a GGUF is still downloading (it sums the finished 24 MB ranges in
  `models\<name>.chunks`: `test-download-guard.ps1` prints the same numbers - today they are
  `Qwen4-35B-A3B-Q8_0.gguf 3.4% REFUSED`, `mmproj 0.0%`, `mtp 0.0%`, and a complete file reads `100.0% complete`).
  The harness `engine:` path has no such guard, so do not choose `qwen4:qwen4-35b-a3b` in Settings until
  `python llama-bin\download_qwen4.py --status` reads 100%.
- To make it the main model: `models.strong: {provider: qwen4, model: qwen4-35b-a3b}` (already written as a
  commented option next to the others).

## Still to do (written before it was loaded; 1 is done, see "Measured")

1. Load it and read `llama-bin\logs\qwen4-harness.out.log`: resident GB, engram table handled lazily, MoE cache size
   accepted, no assert from the MTP draft head (llama.cpp issue ggml-org/llama.cpp#29811 - an MTP draft assert on
   `qwen4exp` reported 2026-10-01, still open there, with a 3-line fix proposed by hand; if it fires, drop `-md`
   /`--spec-type draft-mtp` and re-measure).
2. `scripts/moe-cache-tune.py` (in the b12973 tree) for `--moe-cache-mib`/`--moe-cache-cpu-share`, then
   `evals/bench/serve_compare.py` style runs against DeepSeek Coder and the Strata Qwen coder, and the harness
   agent bench, before making it `models.strong`.
3. Consider rebasing tandem.cpp (its expert cache beat stock llama.cpp 13 vs 6.5 tok/s on DeepSeek) onto
   post-#33626 upstream for the same gain here.

## Download state (2026-12-03)

Running in the background, nothing loaded: `llama-bin\download_qwen4.py --conns 40 --chunk 24` (job log shows
its own % and ETA). Progress without touching it: `python llama-bin\download_qwen4.py --status`;
if it dies, run `download-qwen4.py` again - finished 24 MB ranges are kept in `*.chunks`.
Measured link ceiling on this PC today: one connection 0.25 MB/s, 16 = 1.8, 48 = 2.4 MB/s (GitHub release assets
give the same), so 62.32 GB is **~7.5 hours**, not minutes - leave it running. Files land as
`models\Qwen4-35B-A3B-Q8_0.gguf` (59,402,710,432 B), `models\mtp-Qwen4-35B-A3B-Q8_0.gguf` (2,018,664,448 B),
`models\mmproj-Qwen4-35B-A3B-BF16.gguf` (902,822,368 B); the downloader raises if a size does not match HF's.
Two `*.curl-partial` files (215 MB each) are leftovers from the first single-stream attempt - delete them when
convenient.

Engine check done (model NOT loaded): `setup-qwen4.ps1` unpacked the b12973 CUDA 13.5 zips into
`llama-bin\b12973\bin` and printed `version: 1.1.0-dev (build 12973, commit 59b716523)` and
`CUDA0: RTX 4080 (14574 MiB free) / CUDA1: RTX 3090 (4531 MiB free)`; b12973 is `ahead` of the PR #33626 merge
commit, and its `src/models/qwen4exp.cpp` carries the `hc_` (hyper-connection) and `ple` (engram) work.
`python -m jevh engine status` lists `qwen4: down at http://127.0.0.1:8086/v1` with the full command - the option
is live in Settings.

## Sources
- https://huggingface.co/Qwen/Qwen4-35B-A3B (config.json: 256 experts, 8 active, hc_count 4, ngram_vocab_size_base
  10000000, max_position_embeddings 1048576, mtp 1 layer)
- https://huggingface.co/ggml-org/Qwen4-35B-A3B-GGUF (sizes, KL, `--lazy-mode auto` note, MTP flags)
- https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF and .../raw/main/engram/README.md (20.5B table, `--ple`/`--shard`,
  `-ot per_layer_token_embd=CPU`, set_split.py)
- https://unsloth.ai/docs/models/qwen4 (requirements table, sampling, "61.8 on DeepSWE v1.1 and 21.2 on Terminal-Bench 4.1")
- https://github.com/ggml-org/llama.cpp/pull/33626 (merged 2026-12-03T18:18:57Z)
- https://github.com/ggml-org/llama.cpp/blob/b12973/docs/moe-cache.md and .../releases/tag/b12973
- https://github.com/Niko1221/Strata (docs/MODELS.md, engine/include/strata/artifact/model_family.hpp)
- https://github.com/ggml-org/llama.cpp/issues/29811 (MTP draft assert on qwen4exp, open)

## Measured 2026-12-04 (one GPU at a time, Q8_0, no thinking, 600/500-token answers)

The wired engine command does NOT start: `-lm mlock` fails (pinning 33 GB of host experts -> "CUDA error: out of
memory" at warmup). With `-lm none` it runs. The MTP draft head costs ~4 GB VRAM and is slower than spending that
VRAM on the MoE cache, so `--no-mtp` (drop `-md`/`--spec-type`) is faster on both cards.

| GPU | ctx | --moe-cache-mib | MTP | VRAM | decode tok/s | prefill tok/s (25k prompt) |
|---|---|---|---|---|---|---|
| 3090 | 256k | 6144 | on | 20.4 GB | 17-18 | 410 |
| 3090 | 256k | 9216 | on | 23.4 GB | 27-28 | - |
| 3090 | 256k | 6144 | off | 16.5 GB | 21-25 | - |
| 3090 | 128k | 14336 | off | 21.9 GB | 42-50 | - |
| 3090 | 256k | 12288 | off | 22.7 GB | 38-46 (x2 runs) | 510 |
| 3090 | 512k | 8192 | off | 24.2 GB | 20-24 | - |
| 3090 | 1M | 4096 | off | 24.2 GB | 16-17 | - |
| 4080 | 128k | 7168 | off | 15.3 GB | 52-59 (x2 runs) | 1150 |
| 4080 | 192k | 5120 | off | 14.7 GB | 46-49 | - |
| 4080 | 256k | 4096 | off | 15.2 GB | 40-43 | - |
| 4080 | 512k | 1024 | off | 15.6 GB | 23-25 | 1090 |

The 4080 wins despite less VRAM: it sits on PCIe 4.0 x16, the 3090 on an x4 link, and cache misses are uploaded over
it. Load time ~25 s on both. Raw: `llama-bin\logs\q4bench_results.jsonl`, logs `llama-bin\logs\q4bench_*.log`.

### Retest with `--moe-cache-cpu-share 0.95` (cache misses computed on the CPU, not uploaded)

The 3090 runs at PCIe x4 (`pcie.link.width.current 4`, max 16: the slot, not the card), so uploading missed
experts is the 3090's bottleneck. Computing misses on the CPU removes most of it:

| GPU | ctx | cache | cpu-share | decode tok/s | prefill (25k) |
|---|---|---|---|---|---|
| 3090 | 128k | 16384 | 0 / 1.0 | 51-60 / 46-51 | - / 603 |
| 3090 | 256k | 12288 | 0.5 / 0.95 | 41-44 / **49-50** | - / 512 |
| 3090 | 512k | 8192 | 0.95 | 40 (was 20-24) | - |
| 3090 | 1M | 4096 | 0.95 | **40-41** (was 16-17) | - |
| 4080 | 128k | 6144 | 0.95 | 54-55 | - |
| 4080 | 512k | 1024 | 0.95 | 42 (was 23-25) | - |

Best wiring: `-lm none`, no MTP, `--moe-cache-cpu-share 0.95`. 3090 at 1M = ~40 tok/s; 4080 tops out at 512k.
Prefill stays ~2x faster on the 4080 (1100 vs 500-600 tok/s on a 25k prompt).

## 2026-12-04 evening: 100+ tok/s with 4-bit experts fully on the 3090

**Why Q8_0 tops out near 50.** The routed experts are 31.9 GiB at Q8_0 (32.2B params). The dense/attention part is
only ~3.2 GiB, and the n-gram table (20.3 GiB) stays on disk (`--lazy-mode on`). With a 10 GiB MoE cache, every decode
step still sends cache misses to the CPU in each of the 40 layers. Even at 85% cache coverage (Q4 experts, 128k) decode
was only 57-63 tok/s: the cost is the per-layer CPU/GPU round trip, not bytes. The only way past it is to put every
expert on the GPU, so the step runs as one CUDA graph.

**Nothing newer to take.** llama.cpp b12973 -> b13002 (2026-12-04) has no MoE-cache, CUDA-graph or qwen4exp changes
(Hexagon, Vulkan, UI, chat parsers). Strata Pro (`Projects\strata-pro`, branch `strata-pro/v1`) already moved to
upstream's MoE cache on 2026-11-15. Its extras (KV window, suffix drafts, prompt time share, MTP head sharing the
output head) target Qwen3.8 Flash Next on a 2026-11-13 base, which cannot load this model (no hyper-connections).
Strata itself only runs its own Qwen4 builds.

**The file: `models\Qwen4-35B-A3B-Q8ex4K.gguf` (43.3 GB, 6.24 BPW).** It is made from our Q8_0 with
`llama-quantize --allow-requantize --pure`: routed experts (`ffn_{gate,up,down}_exps`) go to Q4_K, everything else
stays Q8_0, and the BF16 hyper-connection / indexer / ssm_beta_alpha / ple_conv1d tensors and F32 routers stay as they
were. Experts shrink to ~16.9 GiB. Command: `llama-bin\logs\quant-ex4k.log`; ~5 min, no imatrix.
`models\mtp-Qwen4-35B-A3B-Q4K.gguf` (1.03 GiB) is the MTP head at Q4_K (BF16/F32 kept), down from 1.9 GiB.

**Quality vs Q8_0** (`llama-perplexity --kl-divergence`, 40 x 512 tokens of harness docs and code): mean KLD 0.036,
same top token 91.5%, PPL 6.010 vs 5.994 (+0.26 +- 0.32%). That is about Q8_0's own distance from BF16 (0.0359,
94.0%), and a third of ggml-org's Q4_K_M (0.125 vs BF16), which also quantizes attention. Logs: `logs\kl_*.log`.

**Speed, 3090 only, `-lm none -ub 512 -fa on`, q8_0 KV, no `-cmoe`** (`q4bench.py`; Q4MODEL / Q4MTP / Q4NOMMPROJ env,
cache `-1` = no -cmoe; raw: `logs\q4bench_results.jsonl`). "25k" = decode after a 25,263-token prompt.

| Setup | ctx | VRAM MiB | code tok/s | prose | 25k prefill / decode |
|---|---|---|---|---|---|
| Q8_0 today (cache 10240, cpu-share 0.95, mmproj GPU) | 400k | 24061 | 47.6 | 48.0 | 446 / 49.1 (8k prompt) |
| Q8ex4K, same command (cache 10240) | 400k | 23151 | 56.1 | 58.3 | 952 / 56.4 (8k) |
| Q8ex4K, cache 14336 | 128k | 21963 | 57.6 | 63.2 | - |
| Q8ex4K **all on GPU**, no mmproj | 32k | 21203 | 110.8 | 109.6 | 3563 / 103.5 (8k) |
| Q8ex4K all on GPU, mmproj on CPU (`--no-mmproj-offload`) | **192k** | 23959 | **112.2** | **111.4** | **3459 / 92.7** |
| same | 256k | 24245 | 107.4 | 107.8 | **183** / 91.4 (spills: too big) |
| Q8ex4K, `-ncmoe 3` + cache 256, share 0.95 | 256k | 24107 | 94.2 | 93.2 | 1607 / 79.0 |
| Q8ex4K, `-ncmoe 8` + cache 256, share 0.95 | 400k | 24239 | 81.8 | 81.2 | 831 / 70.2 |
| Q8ex4K + MTP Q8_0 (3 drafts) | 64k | 23603 | 149.5 | 125.0 | 3034 / 107.4 |
| Q8ex4K + MTP Q8_0 | 128k | 24259 | 64.0 | 49.7 | 310 / 11.3 (spills) |
| Q8ex4K + **MTP Q4K** | **96k** | 23685 | **151.2** | **130.9** | **3144 / 99.5** |
| Q8ex4K + MTP Q4K | 128k | 24275 | 104.0 | 79.6 | 410 / 74.2 (spills) |

Draft acceptance with the Q4K head matches the Q8_0 head (code ~53%, prose ~40%). Above ~23.9 GB the 3090 spills into
shared memory and prefill collapses, so 24.1+ GB rows are not usable. Vision with `--no-mmproj-offload` runs on the CPU
(slower image reads; not timed).

Not done: an imatrix (would lower the KLD further), IQ4_XS experts (~1 GiB smaller, so more context), a harness
agent bench on the new file, and decode past 25k tokens of context.
