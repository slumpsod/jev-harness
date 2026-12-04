#!/usr/bin/env bash
# Start Qwen4-35B-A3B (Q8_0) on llama.cpp's server: the OpenAI API on http://127.0.0.1:8083/v1 (the port Strata used, so
# the config, watchdog and benchmarks are unchanged), llama.cpp's chat page on http://127.0.0.1:8083/. Ctrl-C stops it.
# 400k context with a q8_0 KV cache and MTP speculative decoding (2-token drafts): about 43 GB resident; the 20 GB
# n-gram table stays on disk (llama.cpp's default --lazy-mode auto). Measured on this M2 Max: 58 tok/s near empty,
# 30 tok/s at 400k without MTP. Back to Strata: mac/start_strata.sh (see mac/install_autostart.sh).
#   mac/start_qwen4.sh
set -euo pipefail
MODELS="${QWEN4_DIR:-$HOME/models/qwen4-35b-a3b}"
SERVER="${LLAMA_SERVER:-$HOME/models/build/llama.cpp/build/bin/llama-server}"
NAME="${QWEN4_MODEL_NAME:-qwen4-35b-a3b}"
PORT="${QWEN4_PORT:-8083}"
CTX="${QWEN4_CTX:-409600}"
for f in "$SERVER" "$MODELS/Qwen4-35B-A3B-Q8_0.gguf" "$MODELS/mtp-Qwen4-35B-A3B-Q8_0.gguf"; do
  [ -e "$f" ] || { echo "missing $f" >&2; exit 1; }
done
if curl -sf "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; then
  echo "something is already serving on :$PORT"; curl -s "http://127.0.0.1:$PORT/v1/models"; echo; exit 0
fi
exec "$SERVER" \
  -m "$MODELS/Qwen4-35B-A3B-Q8_0.gguf" \
  -md "$MODELS/mtp-Qwen4-35B-A3B-Q8_0.gguf" --spec-type draft-mtp --spec-draft-n-max 2 \
  -fa on -np 1 -c "$CTX" -ctk q8_0 -ctv q8_0 \
  --alias "$NAME" --host 127.0.0.1 --port "$PORT"
