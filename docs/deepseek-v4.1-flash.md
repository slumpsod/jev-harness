# DeepSeek V4.1 Flash 1017 as the strong model

**Status: UNVERIFIED as a harness model.** It is served, and the speed numbers below were measured on Jed's PC on
2026-11-18. Whether it does the harness's work better than the Qwen3.8 Flash-Next Coder it replaces has not been
measured yet: `evals/bench/deepseek_serve.py` was written for that and has not been run. See "Still to do" below.

## What runs

| | |
|---|---|
| Model | DeepSeek-V4.1-Flash-1017 **GSQ-RCO Coder IQ2_XXS** (ISTA-DASLab). Pruned to 192 of 384 experts, 6 active per token, 40 layers. Experts are IQ1_M / IQ2_XXS / IQ2_XS (66 GB); the shards total 72 GB. Shard 6 is the 110 GB Engram IQ4_NL table, read from the SSD a row at a time. Vision through the BF16 mmproj. |
| Engine | **tandem.cpp v0.4.0** (github.com/ewhacc/tandem.cpp, 2026-11-18): llama.cpp (base f5222f25) plus an expert cache. Experts used often stay on the GPUs; a miss is split between CPU and GPU. Built natively on Windows: `llama-bin/deepseek/build-tandem-windows.ps1`. |
| Placement | Every layer on the GPUs (`-ngl 99`) except the experts. Experts for layers 29–31 go on the 4080 and 32–39 on the 3090; the rest stay in RAM behind the cache (`--moe-cache-mib auto --moe-cache-margin-mib 1500`, `LLAMA_MOE_UBATCH=2048`). About 21 GB of RAM stays free. |
| Context | 131072, one slot, flash attention. A **256K** choice (`deepseek-256k`, port 8087, `-c 262144`) is in Settings too: the model is trained to 1M (YaRN from 64K) and its KV cache is small (one KV head, compressed layers). The bigger window takes VRAM from the expert cache. **Not yet loaded or measured.** |
| Where | `config.local.yaml`: provider `deepseek` (port 8085) with an `engine:` block, and `models.strong` pointing at it. The harness starts it when a call finds it down (`jevh/engine.py`). |
| Request settings | DeepSeek's own: temperature 1.0, top_p 1.0. Thinking depth `chat_template_kwargs.reasoning_effort` (1–100 or low/medium/high/max). |

```
paragon engine status            # running? pid, command, how long it took to load
paragon engine stop deepseek     # frees both GPUs and ~45 GB of RAM
paragon engine start deepseek    # or just use the harness: the first call starts it (about 20 s warm, minutes cold)
```

**Swapping with the Qwen coder:** in the dashboard, go to Settings > Model, pick
`qwen3.8-flash-next-coder-iq1_m · strata`, and Save. DeepSeek unloads and the Qwen coder loads with Strata's 3090-only
preset ("Coder IQ1_M 256K 3090"; the 4080 stays free). Pick DeepSeek to swap back. Both providers have `engine:` blocks
that name each other in `swaps_with`. Measured through the hub on 2026-11-18: DeepSeek to Qwen in 88 s, Qwen to
DeepSeek in 46–48 s (model files still cached). A harness turn on the Qwen coder ran at 63 tok/s.

## Measured (2026-11-18, RTX 4080 16 GB + RTX 3090 24 GB, 64 GB RAM, i7-14700K, Crucial T700)

`evals/bench/deepseek_probe.py` replays a real harness session (an 18.5k-token `high_end_dev` checkpoint). It sends
the session cold, then three follow-up steps that reuse the start, the way a worker grows its prompt. Each setup ran
2 repeats and 6 steps, timed from the client.

| Engine and setup | Cold read, 18.5k tokens | Wait before each next step | Writing speed |
|---|---|---|---|
| **tandem.cpp, 11 expert layers on the GPUs (current)** | 110 s (71–158) | **3.4 s** | **13.2 tok/s** (11–16) |
| tandem.cpp, all experts in RAM (`-cmoe`), RAM nearly full | 404 s (137–670) | 5.3 s | 10.4 tok/s (5–22) |
| llama.cpp b12521, `-fit` (whole layers' experts on the GPUs) | 144 s | 1.8 s | 6.5 tok/s |
| llama.cpp b12521 + DSpark drafter (n-max 3, 50–70% accepted) | about the same | about the same | 6.9–7.9 tok/s |
| Strata, last DeepSeek engine (strata-dsv41 0.1.59) | fails | | |
| *Reference: Qwen3.8 Flash-Next Coder IQ1_M on Strata* | | | *68–90 tok/s* |

On short prompts, tandem writes at 15.8–19.0 tok/s.

What these show:
- **The expert cache is what helps.** tandem writes about twice as fast as llama.cpp on the same files. That is the
  same gap others report: llamaperf measured tandem 14.2, Strata 10.4 and llama.cpp 7.4 tok/s on a 16 GB GPU with
  64 GB of RAM.
- **Placement matters for RAM, not speed.** With every expert in RAM, the 66 GB of experts did not fit in 64 GB. The
  OS paged them from the SSD, and the first cold read took 11 minutes. Pinning 11 layers' experts on the GPUs keeps
  21 GB free and makes cold reads steady. Writing speed was the same either way.
- **llama.cpp is CPU-bound** at about 6 tok/s, whatever the thread count (8 P-cores 6.3, 16 threads 6.1, 20 threads
  5.9), with vision on or off. Using 4 experts per token instead of 6 only gave 6.9.
- **Strata is out.** Strata dropped DeepSeek after 0.2.13 (0.2.15 refuses the model). Its last DeepSeek engine,
  0.1.59, fails on harness-sized prompts: "ds4 gguf rows: a low-bit type not covered" (the IQ1_M experts), then CUDA
  out of memory, then it hangs.
- Even at its best, DeepSeek writes about **6× slower than the Qwen coder**. A harness turn that writes a lot of code
  or thinking will take much longer. Whether better answers make up for that is what `deepseek_serve.py` measures.

## Pitfalls found

- **Only the last `-ot` counts.** Both this tandem build and current llama.cpp keep only the last `-ot` and print
  "DEPRECATED: argument '-ot' specified multiple times". Give one comma-separated value, GPU rules first and
  `exps=CPU` last.
- An ubatch of 4096 needs a 10.8 GB compute buffer: out of memory. Use 2048.
- With 13 expert layers on the GPUs, the 5.2 GB compute buffer did not fit on the 3090. 11 layers fit.
- llama.cpp's `-fit` leaves the DSpark drafter out of its sums. With the drafter, use
  `-fitt 1024,10000 -devd CUDA1 --spec-draft-n-ubatch 512`.
- **DSpark on tandem crashes** right after the drafter starts (an empty error line). With the drafter, the cache also
  has too little VRAM for most layers. Not pursued: the drafter only gave llama.cpp about 15%.
- **Three fixes to build tandem with MSVC**, all in the build script: `__atomic_thread_fence` becomes
  `_ReadWriteBarrier`, `setenv` becomes `_putenv_s`, and `clock_gettime` becomes `timespec_get`. tandem's x86 2-bit
  CPU kernels (`LLAMA_MOE_Q2_X86`) need GCC or Clang, and its O_DIRECT RAM arena is Linux-only, so the Windows build
  runs without both. A Clang (or WSL) build might write faster. Not tried.

## Other people's results

- **llamaperf** (5070 Ti 16 GB + 64 GB RAM, the same model family): tandem 14.2, Strata 10.4, llama.cpp 7.4 tok/s.
  That matches what was measured here.
- **sybil dsv41-flash-offload**: EXL3 only, Linux, one GPU, 19 tok/s with 256 GB of RAM. Not usable here.
- **The ISTA-DASLab model card** asks for llama.cpp b11870 or later. It reports SWE-bench Verified 77.0 for this
  pruned Coder build, against 81.2 for the full model.
- **Unsloth's guide**: temperature 1.0, top_p 1.0, and `reasoning_effort` for thinking depth.

## Still to do (until then, treat it as unverified)

1. Run the end-to-end bench: full harness turns, DeepSeek against the Qwen coder, on the 6 hidden-test coding tasks
   (the regression set) and ARC, 2+ repeats:
   ```
   python evals/bench/deepseek_serve.py --servers qwen_coder,ds_tandem --tandem-server C:/Users/Jedidiah/Projects/tandem.cpp/tandem/build/bin/Release/llama-server.exe --model-dir C:/Users/Jedidiah/Projects/llama-bin/deepseek
   python evals/bench/deepseek_serve.py --holdout --arc 8 --coding 0 --servers qwen_coder,ds_tandem ...
   ```
   **DeepSeek is the wrong pick if** it solves fewer coding tasks than the Qwen coder, or loses any task the Qwen
   coder solves. It is also the wrong pick if it only matches the Qwen coder while taking several times as long.
2. Untuned guesses: `reasoning_effort` 50, cache margin 1500 MiB, 11 GPU expert layers (3 + 8), 20 threads.
