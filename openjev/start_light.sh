#!/usr/bin/env bash
# Light Jev on a Mac or Linux box (what start_laya.bat + start_systemone.bat do on Windows): the Laya bridge (:33004)
# on the CPU, then the System One adapter (:33001), in the background; logs in ./logs.
# The checkpoint: openjev/models/laya-harness (copy it from the PC that has it), or set LAYA_CHECKPOINT.
# LAYA_DEVICE=cpu by default here (no CUDA on a Mac); LAYA_ONNX=<file> uses ONNX Runtime instead (README "On the CPU").
set -euo pipefail
cd "$(dirname "$0")"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
CKPT="${LAYA_CHECKPOINT:-$PWD/models/laya-harness}"
[ -d "$CKPT" ] || { echo "no Laya checkpoint at $CKPT: copy openjev/models/laya-harness from the PC that has it" >&2; exit 1; }
export LAYA_DEVICE="${LAYA_DEVICE:-cpu}" LAYA_THREADS="${LAYA_THREADS:-8}" LAYA_CHECKPOINT="$CKPT"
mkdir -p logs
if ! curl -sf "http://127.0.0.1:${LAYA_BRIDGE_PORT:-33004}/health" >/dev/null 2>&1; then
  nohup "$PY" laya_bridge.py > logs/laya.log 2>&1 &
  echo "laya bridge: pid $!, loading"
  for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:${LAYA_BRIDGE_PORT:-33004}/health" >/dev/null 2>&1 && break; sleep 2; done
fi
if ! curl -sf "http://127.0.0.1:${SYSTEMONE_PORT:-33001}/health" >/dev/null 2>&1; then
  nohup "$PY" systemone.py > logs/adapter.log 2>&1 &
  echo "adapter: pid $! on :${SYSTEMONE_PORT:-33001}"
fi
curl -s "http://127.0.0.1:${LAYA_BRIDGE_PORT:-33004}/health" || echo "the Laya bridge is not up yet: see openjev/logs/laya.log"
